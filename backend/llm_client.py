"""Async OpenAI-compatible client for llama-server (llama.cpp)."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, AsyncIterator, Optional

import httpx

_CTX_ERR_NUMS_RE = re.compile(
    r"request\s*\((\d+)\s*tokens?\)\s*exceeds\s+the\s+available\s+context\s+size\s*\((\d+)\s*tokens?\)",
    re.IGNORECASE,
)


def format_llm_error(exc: BaseException) -> str:
    """Return a non-empty, user-readable error summary for any LLM/HTTP exception."""
    detail = str(exc).strip()
    if isinstance(exc, httpx.ReadTimeout):
        return "応答がタイムアウトしました（モデル処理に時間がかかっています / ReadTimeout）"
    if isinstance(exc, httpx.ConnectTimeout):
        return "llama-serverへの接続がタイムアウトしました（ConnectTimeout）"
    if isinstance(exc, httpx.WriteTimeout):
        return "リクエスト送信がタイムアウトしました（WriteTimeout）"
    if isinstance(exc, httpx.PoolTimeout):
        return "HTTP接続プールの待機がタイムアウトしました（PoolTimeout）"
    if isinstance(exc, httpx.ConnectError):
        base = "llama-serverに接続できません（起動中または停止している可能性があります）"
        return f"{base}: {detail}" if detail else base
    if isinstance(exc, httpx.RemoteProtocolError):
        base = "llama-serverとの接続が途中で切断されました"
        return f"{base}: {detail}" if detail else base
    if isinstance(exc, (httpx.ReadError, httpx.WriteError)):
        base = "通信中にソケットエラーが発生しました"
        return f"{base}: {detail}" if detail else base
    if isinstance(exc, RuntimeError) and "503" in detail and "loading model" in detail.lower():
        return "AIモデルを読み込み中です（準備完了までしばらくお待ちください）"
    return detail or type(exc).__name__


def is_retryable_pre_token_error(exc: BaseException) -> bool:
    """Return True if exc is a transient connection/503 failure safe to retry before any token."""
    if isinstance(exc, (httpx.RemoteProtocolError, httpx.ReadError)):
        return True
    if isinstance(exc, RuntimeError):
        msg = str(exc)
        if msg.startswith("llama-server HTTP 503:") and "loading model" not in msg.lower():
            return True
    return False


def compute_thinking_budget(user_text: str, settings: dict[str, Any]) -> int:
    """Scale Micro Thinking budget (default 30..500 tokens) proportionally to input length."""
    min_b = max(0, int(settings.get("micro_thinking_min_budget", 30)))
    max_b = max(min_b, int(settings.get("micro_thinking_max_budget", 500)))
    clean = (user_text or "").strip()
    if not clean:
        return min_b
    # Scale smoothly across 0..240 chars (typical messenger input range)
    ratio = min(1.0, len(clean) / 240.0)
    return int(round(min_b + (max_b - min_b) * ratio))


def extract_user_input_hint(messages: list[dict[str, str]]) -> str:
    """Return the last user text without the <context>/<reminder> suffix we append to it."""
    for m in reversed(messages):
        if m.get("role") == "user" and m.get("content"):
            text = str(m["content"])
            if text.startswith("<context>\n"):
                return ""
            return text.split("\n\n<context>\n", 1)[0]
    return ""


def is_micro_thinking_active(settings: dict[str, Any]) -> bool:
    return bool(
        not settings.get("llm_disable_thinking", False)
        and settings.get("micro_thinking_enabled", True)
    )


def reserve_output_tokens(
    messages: list[dict[str, str]], settings: dict[str, Any], max_tokens: int
) -> int:
    """Return the full output allowance (visible reply + thinking) for context budgeting."""
    if not is_micro_thinking_active(settings):
        return int(max_tokens)
    return int(max_tokens) + compute_thinking_budget(extract_user_input_hint(messages), settings)


class ContextSizeExceededError(RuntimeError):
    """Raised when llama-server rejects a request due to exceeding n_ctx."""

    def __init__(
        self,
        message: str,
        *,
        n_prompt_tokens: int = 0,
        n_ctx: int = 0,
        raw_body: str = "",
    ) -> None:
        super().__init__(message)
        self.n_prompt_tokens = int(n_prompt_tokens or 0)
        self.n_ctx = int(n_ctx or 0)
        self.raw_body = raw_body


class LLMClient:
    """Async streaming client for local llama-server."""

    def __init__(self, timeout_seconds: float = 300.0) -> None:
        self._default_read_timeout = float(timeout_seconds)
        self._timeout = httpx.Timeout(
            connect=10.0,
            read=self._default_read_timeout,
            write=30.0,
            pool=30.0,
        )
        self._client: Optional[httpx.AsyncClient] = None
        self._client_loop: Optional[asyncio.AbstractEventLoop] = None
        self.last_timings: dict[str, Any] = {}
        self.detected_n_ctx: Optional[int] = None
        self._detected_n_ctx_url: str = ""
        self._props_failed_at: dict[str, float] = {}

    def _get_client(self) -> httpx.AsyncClient:
        """Return a reusable keep-alive AsyncClient bound to the active event loop."""
        loop = asyncio.get_running_loop()
        if self._client is None or self._client.is_closed or self._client_loop is not loop:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                limits=httpx.Limits(
                    max_keepalive_connections=2,
                    max_connections=6,
                    keepalive_expiry=30.0,
                ),
            )
            self._client_loop = loop
        return self._client

    async def aclose(self) -> None:
        """Close the underlying HTTP connection pool."""
        if self._client is not None and not self._client.is_closed:
            try:
                await self._client.aclose()
            except Exception:
                pass
        self._client = None
        self._client_loop = None

    async def reset_client(self) -> None:
        """Reset the keep-alive HTTP client after a broken connection."""
        await self.aclose()

    @staticmethod
    def _normalize_base_url(base_url: str) -> str:
        url = (base_url or "http://localhost:8080/v1").strip().rstrip("/")
        if not url.endswith("/v1"):
            url = f"{url}/v1"
        return url

    @staticmethod
    def _headers(settings: dict[str, Any]) -> dict[str, str]:
        api_key = (settings.get("llm_api_key") or "sk-local").strip()
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }

    @staticmethod
    def _parse_context_exceeded(body_text: str) -> Optional[ContextSizeExceededError]:
        """Return ContextSizeExceededError if body_text represents a llama-server ctx overflow."""
        err_type = ""
        err_msg = ""
        n_prompt = 0
        n_ctx = 0
        try:
            parsed = json.loads(body_text)
            err_obj = parsed.get("error") if isinstance(parsed, dict) else None
            if isinstance(err_obj, dict):
                err_type = str(err_obj.get("type") or "")
                err_msg = str(err_obj.get("message") or "")
                n_prompt = int(err_obj.get("n_prompt_tokens") or 0)
                n_ctx = int(err_obj.get("n_ctx") or 0)
        except Exception:
            pass

        if (
            err_type == "exceed_context_size_error"
            or "exceed_context_size_error" in body_text
            or "exceeds the available context size" in body_text.lower()
        ):
            if n_prompt <= 0 or n_ctx <= 0:
                m = _CTX_ERR_NUMS_RE.search(err_msg or body_text)
                if m:
                    n_prompt = n_prompt or int(m.group(1))
                    n_ctx = n_ctx or int(m.group(2))
            return ContextSizeExceededError(
                f"llama-server HTTP 400: {body_text[:300]}",
                n_prompt_tokens=n_prompt,
                n_ctx=n_ctx,
                raw_body=body_text,
            )
        return None

    async def detect_n_ctx(self, settings: dict[str, Any]) -> Optional[int]:
        """Probe llama-server /props (with 15s failure cooldown) to cache server n_ctx."""
        base_url = self._normalize_base_url(settings.get("llm_base_url", ""))
        if self._detected_n_ctx_url == base_url and self.detected_n_ctx:
            return self.detected_n_ctx
        failed_at = self._props_failed_at.get(base_url)
        if failed_at is not None and (time.monotonic() - failed_at) < 15.0:
            return self.detected_n_ctx if self._detected_n_ctx_url == base_url else None
        origin = base_url[:-3] if base_url.endswith("/v1") else base_url
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(1.5)) as client:
                resp = await client.get(f"{origin}/props", headers=self._headers(settings))
                if resp.status_code == 200:
                    data = resp.json()
                    gen = data.get("default_generation_settings") if isinstance(data, dict) else None
                    raw_ctx = (
                        gen.get("n_ctx")
                        if isinstance(gen, dict)
                        else (data.get("n_ctx") if isinstance(data, dict) else None)
                    )
                    if raw_ctx and int(raw_ctx) > 0:
                        self._props_failed_at.pop(base_url, None)
                        self.detected_n_ctx = int(raw_ctx)
                        self._detected_n_ctx_url = base_url
                        return self.detected_n_ctx
        except Exception:
            pass
        self._props_failed_at[base_url] = time.monotonic()
        return self.detected_n_ctx if self._detected_n_ctx_url == base_url else None

    async def check_ready(self, settings: dict[str, Any]) -> tuple[bool, str]:
        """Lightweight readiness check before launching background LLM jobs.

        /health is a llama-server endpoint. Other OpenAI-compatible backends such as
        Ollama answer 404 there, which still proves the server is up.
        """
        base_url = self._normalize_base_url(settings.get("llm_base_url", ""))
        origin = base_url[:-3] if base_url.endswith("/v1") else base_url
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(1.5)) as client:
                resp = await client.get(f"{origin}/health")
                if resp.status_code == 503:
                    return False, "loading"
                if resp.status_code >= 500:
                    return False, f"http_{resp.status_code}"
                return True, "ok"
        except Exception as exc:
            return False, format_llm_error(exc)

    async def stream_chat_completions(
        self,
        messages: list[dict[str, str]],
        settings: dict[str, Any],
        *,
        user_input_hint: str = "",
    ) -> AsyncIterator[str]:
        """Call OpenAI-compatible /v1/chat/completions with stream=True and yield text chunks."""
        base_url = self._normalize_base_url(settings.get("llm_base_url", ""))
        endpoint = f"{base_url}/chat/completions"
        self.last_timings = {}

        raw_timeout = settings.get("llm_timeout_seconds", self._default_read_timeout)
        try:
            req_read_timeout = max(30.0, min(900.0, float(raw_timeout)))
        except (TypeError, ValueError):
            req_read_timeout = self._default_read_timeout
        req_timeout = httpx.Timeout(
            connect=10.0,
            read=req_read_timeout,
            write=30.0,
            pool=30.0,
        )

        configured_max_tokens = int(settings.get("max_tokens", 256))
        payload: dict[str, Any] = {
            "messages": messages,
            "stream": True,
            "cache_prompt": bool(settings.get("llm_cache_prompt", True)),
            "temperature": float(settings.get("temperature", 0.80)),
            "min_p": float(settings.get("min_p", 0.05)),
            "repeat_penalty": float(settings.get("repeat_penalty", 1.05)),
            "presence_penalty": float(settings.get("presence_penalty", 0.15)),
            "top_p": float(settings.get("top_p", 0.95)),
            "top_k": int(settings.get("top_k", 64)),
            "max_tokens": configured_max_tokens,
        }
        model = (settings.get("llm_model") or "").strip()
        if model:
            payload["model"] = model
        if settings.get("llm_disable_thinking", False):
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        elif is_micro_thinking_active(settings):
            hint = user_input_hint or extract_user_input_hint(messages)
            budget = compute_thinking_budget(hint, settings)
            payload["chat_template_kwargs"] = {
                "enable_thinking": True,
                "thinking_budget": budget,
            }
            payload["thinking_budget"] = budget
            # llama-server ignores "thinking_budget" and only enforces this key
            payload["thinking_budget_tokens"] = budget
            payload["max_tokens"] = configured_max_tokens + budget

        client = self._get_client()
        async with client.stream(
            "POST",
            endpoint,
            headers=self._headers(settings),
            json=payload,
            timeout=req_timeout,
        ) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                body_text = body.decode("utf-8", errors="replace")
                ctx_err = self._parse_context_exceeded(body_text)
                if ctx_err is not None:
                    if ctx_err.n_ctx > 0:
                        self.detected_n_ctx = ctx_err.n_ctx
                        self._detected_n_ctx_url = base_url
                    raise ctx_err
                raise RuntimeError(
                    f"llama-server HTTP {resp.status_code}: {body_text[:300]}"
                )

            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if isinstance(chunk.get("timings"), dict):
                    self.last_timings = chunk["timings"]
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                content = delta.get("content")
                if content:
                    yield content

    async def test_connection(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Check llama-server availability and return loaded models + latency."""
        base_url = self._normalize_base_url(settings.get("llm_base_url", ""))
        origin = base_url[:-3] if base_url.endswith("/v1") else base_url
        started = time.perf_counter()

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(8.0)) as client:
                models_resp = await client.get(
                    f"{base_url}/models", headers=self._headers(settings)
                )
                latency_ms = round((time.perf_counter() - started) * 1000, 1)
                if models_resp.status_code == 200:
                    data = models_resp.json()
                    models = [m.get("id", "unknown") for m in data.get("data", [])]
                    return {
                        "ok": True,
                        "endpoint": base_url,
                        "latency_ms": latency_ms,
                        "models": models,
                        "message": "llama-server 接続成功",
                    }

                # Fallback /health check
                health_resp = await client.get(f"{origin}/health")
                latency_ms = round((time.perf_counter() - started) * 1000, 1)
                if health_resp.status_code < 400:
                    return {
                        "ok": True,
                        "endpoint": base_url,
                        "latency_ms": latency_ms,
                        "models": [],
                        "message": f"llama-server 稼働中 (/health: {health_resp.status_code})",
                    }
                return {
                    "ok": False,
                    "endpoint": base_url,
                    "latency_ms": latency_ms,
                    "models": [],
                    "message": f"HTTP {models_resp.status_code} が返されました",
                }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            return {
                "ok": False,
                "endpoint": base_url,
                "latency_ms": latency_ms,
                "models": [],
                "message": f"接続できませんでした: {exc}",
            }

    async def get_embedding(
        self, text: str, settings: dict[str, Any]
    ) -> Optional[list[float]]:
        """Optional embedding lookup against llama-server /v1/embeddings."""
        base_url = self._normalize_base_url(settings.get("llm_base_url", ""))
        payload: dict[str, Any] = {"input": text}
        emb_model = (settings.get("rag_embedding_model") or settings.get("llm_model") or "").strip()
        if emb_model:
            payload["model"] = emb_model

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
                resp = await client.post(
                    f"{base_url}/embeddings", headers=self._headers(settings), json=payload
                )
                if resp.status_code != 200:
                    return None
                data = resp.json().get("data") or []
                if data and isinstance(data[0].get("embedding"), list):
                    return [float(x) for x in data[0]["embedding"]]
        except Exception:
            return None
        return None
