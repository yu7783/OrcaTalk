"""FastAPI backend hub and WebSocket server for OrcaTalk."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.auth import PairingManager
from backend.chat_engine import ChatEngine, ConnectionManager
from backend.config import (
    DB_PATH,
    DEFAULT_WORLD_REPO_URL,
    DEFAULT_WORLD_SOCIAL,
    FRONTEND_DIR,
    PRESET_CHARACTERS,
    WORLDS_DIR,
)
from backend.database import Database
from backend.discovery import LanDiscoveryServer, build_discovery_payload
from backend.features import LOCAL_ONLY_PREFIXES, FeatureContext, build_feature_routers
from backend.llm_client import LLMClient
from backend.qr_gen import render_qr_png_bytes
from backend.rag import retrieve_lore
from backend.remote_access import RemoteAccessManager
from backend.schedule import parse_hhmm_to_minutes
from backend.social_network import register_world_social_data
from backend.stamps import STAMPS
from backend.world_store import WorldStore


# ------------------------------------------------------------------
# Pydantic request schemas
# ------------------------------------------------------------------
MAX_MESSAGE_CHARS = 4000
_PAUSED_MESSAGE = "データを復元中です。少し待ってからもう一度試してください。"


class SendMessageRequest(BaseModel):
    character_id: Optional[int] = None
    text: str = Field(default="", max_length=MAX_MESSAGE_CHARS)
    stamp: Optional[str] = None  # sent instead of the text


class CharacterPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    subtitle: str = ""
    avatar_text: str = ""
    avatar_color: str = "#2391A6"
    avatar_image: str = ""
    user_name: str = "あなた"
    persona: str = Field(..., min_length=1)
    speech_style: str = ""
    ng_rules: str = ""
    author_note: str = ""
    relationship_stage: str = ""
    current_mood: str = ""
    current_scenario: str = ""
    example_dialogues: list[dict[str, str]] = Field(default_factory=list)
    topic_seeds: list[str] = Field(default_factory=list)
    group_tag: str = "友だち"
    is_favorite: bool = False
    is_muted: bool = False
    proactive_enabled: bool = True
    activate: bool = False


class CharacterFlagsPayload(BaseModel):
    group_tag: Optional[str] = None
    is_favorite: Optional[bool] = None
    is_muted: Optional[bool] = None
    proactive_enabled: Optional[bool] = None


class CreateGroupPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    subtitle: str = ""
    avatar_text: str = ""
    avatar_color: str = "#6366F1"
    user_name: str = ""  # empty = inherit what the members call the user
    current_scenario: str = ""
    persona: str = ""
    member_ids: list[int] = Field(..., min_length=2)
    activate: bool = True


class UpdateGroupMembersPayload(BaseModel):
    member_ids: list[int] = Field(..., min_length=2)
    name: Optional[str] = None
    subtitle: Optional[str] = None
    current_scenario: Optional[str] = None


class LorePayload(BaseModel):
    character_id: int
    title: str = Field(..., min_length=1, max_length=120)
    category: str = "背景設定"
    keywords: str = ""
    content: str = Field(..., min_length=1)
    priority: int = Field(default=5, ge=1, le=10)
    always_include: bool = False
    enabled: bool = True


class LoreSearchRequest(BaseModel):
    character_id: int
    query: str = ""


class ProactiveTriggerRequest(BaseModel):
    character_id: Optional[int] = None
    mode: str = "initial"


class BoostStartRequest(BaseModel):
    duration_minutes: int = Field(default=30, ge=1, le=720)
    character_id: Optional[int] = None
    interval_minutes: float = Field(default=1.0, ge=0.33, le=30.0)
    fire_immediately: bool = True


class PairClaimRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=16)
    secret: Optional[str] = None
    device_name: str = "Androidスマホ"


class QuickPairClaimRequest(BaseModel):
    device_name: str = "Androidスマホ"


class WorldInstallRequest(BaseModel):
    item_type: str = Field(..., pattern="^(world|group|character)$")
    path: str = Field(..., min_length=1)
    repo_url: Optional[str] = None
    refresh: bool = False


def _host_only(netloc: str) -> str:
    """Return the lowercase host part of a ``host[:port]`` value (IPv6 brackets removed)."""
    try:
        return (urlsplit(f"//{netloc.strip()}").hostname or "").lower()
    except ValueError:
        return ""


def _is_untrusted_browser_context(headers: Any) -> bool:
    """Detect requests a foreign web page made through the user's own browser.

    Being on localhost is not proof of trust: any site can open ws://localhost:8000
    (cross-origin) or resolve its own domain to 127.0.0.1 (DNS rebinding).
    """
    host_hdr = (headers.get("host") or "").strip()
    host = _host_only(host_hdr)
    if host:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            # Rebinding needs a public DNS name; local machine names have no dot.
            if "." in host and not host.endswith((".local", ".localhost")):
                return True
    origin = (headers.get("origin") or "").strip()
    if not origin:
        return False
    try:
        return urlsplit(origin).netloc.lower() != host_hdr.lower()
    except ValueError:
        return True


def is_local_trusted_request(client_host: Optional[str], headers: Any) -> bool:
    """Return True only for direct localhost traffic (never proxied tunnel traffic)."""
    for hdr in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip"):
        if headers.get(hdr):
            return False
    if _is_untrusted_browser_context(headers):
        return False
    return client_host in ("127.0.0.1", "::1", "localhost")


def is_private_lan_request(client_host: Optional[str], headers: Any) -> bool:
    """Return True only for direct private/loopback LAN traffic (never proxied remote)."""
    for hdr in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip"):
        if headers.get(hdr):
            return False
    if not client_host or _is_untrusted_browser_context(headers):
        return False
    if client_host == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(client_host)
        return addr.is_loopback or addr.is_private
    except ValueError:
        return False


def _extract_bearer(headers: Any) -> Optional[str]:
    auth = headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


def create_app(db_path: Path | str = DB_PATH, worlds_dir: Path | str = WORLDS_DIR) -> FastAPI:
    db = Database(db_path)
    register_world_social_data(DEFAULT_WORLD_SOCIAL)
    world_store = WorldStore(Path(worlds_dir))
    llm_client = LLMClient()
    ws_manager = ConnectionManager()
    engine = ChatEngine(db=db, llm_client=llm_client, ws_manager=ws_manager)
    pairing_mgr = PairingManager(db=db)
    remote_mgr = RemoteAccessManager(port=8000)
    discovery_srv = LanDiscoveryServer(
        payload_builder=lambda: build_discovery_payload(
            remote_status=remote_mgr.get_status(db.get_settings()),
            pairing_open=pairing_mgr.has_active_session(),
        )
    )

    async def _broadcast_remote_status() -> None:
        st = remote_mgr.get_status(db.get_settings())
        await ws_manager.broadcast(
            {
                "type": "remote_updated",
                "remote_url": st["effective_remote_url"],
                "remote": st,
            }
        )

    remote_mgr.set_status_callback(_broadcast_remote_status)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        proactive_task = asyncio.create_task(engine.proactive_loop())
        tunnel_start_task: Optional[asyncio.Task[None]] = None
        if os.environ.get("ORCATALK_DISABLE_DISCOVERY") != "1":
            await discovery_srv.start()

        async def _auto_start_tunnel() -> None:
            try:
                cfg = db.get_settings()
                res = await remote_mgr.start_cloudflare_tunnel(cfg)
                if res.get("ok"):
                    await _broadcast_remote_status()
            except asyncio.CancelledError:
                return
            except Exception:
                return

        init_cfg = db.get_settings()
        if (
            os.environ.get("ORCATALK_AUTO_TUNNEL") == "1"
            and init_cfg.get("auto_start_tunnel", True)
            and remote_mgr.get_status(init_cfg)["cloudflared_available"]
        ):
            tunnel_start_task = asyncio.create_task(_auto_start_tunnel())

        app.state.db = db
        app.state.engine = engine
        app.state.pairing_mgr = pairing_mgr
        app.state.remote_mgr = remote_mgr
        app.state.discovery_srv = discovery_srv
        app.state.world_store = world_store
        try:
            yield
        finally:
            proactive_task.cancel()
            if tunnel_start_task is not None and not tunnel_start_task.done():
                tunnel_start_task.cancel()
                try:
                    await tunnel_start_task
                except asyncio.CancelledError:
                    pass
            discovery_srv.stop()
            await engine.cancel_pending_tasks()
            await remote_mgr.stop_cloudflare_tunnel()
            await llm_client.aclose()
            try:
                await proactive_task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title="OrcaTalk Local LLM Chat", lifespan=lifespan)
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.middleware("http")
    async def remote_auth_middleware(request: Request, call_next: Any) -> Any:
        path = request.url.path
        if not path.startswith("/api/"):
            return await call_next(request)
        if engine.is_paused and request.method != "GET" and not path.startswith("/api/backup"):
            return JSONResponse(status_code=503, content={"detail": _PAUSED_MESSAGE})
        if path in ("/api/health", "/api/pair/claim", "/api/pair/quick-claim"):
            return await call_next(request)

        client_host = request.client.host if request.client else None
        is_local = is_local_trusted_request(client_host, request.headers)

        # PC-local management endpoints for pairing & remote tunnel
        if (
            path.startswith("/api/pair/create")
            or path.startswith("/api/pair/devices")
            or path.startswith("/api/remote/")
            or path.startswith(LOCAL_ONLY_PREFIXES)
        ):
            if not is_local:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "PCローカル操作専用エンドポイントです。"},
                )
            return await call_next(request)

        if not is_local and db.get_settings().get("require_auth_remote", True):
            token = _extract_bearer(request.headers)
            if not pairing_mgr.verify_bearer(token):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "認証が必要です。PCのQRコードでペアリングしてください。"},
                )
        return await call_next(request)

    # ------------------------------------------------------------------
    # WebSocket endpoint
    # ------------------------------------------------------------------
    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        client_host = websocket.client.host if websocket.client else None
        is_local = is_local_trusted_request(client_host, websocket.headers)
        if not is_local and db.get_settings().get("require_auth_remote", True):
            token = _extract_bearer(websocket.headers) or websocket.query_params.get("token")
            if not pairing_mgr.verify_bearer(token):
                await websocket.close(code=4401, reason="Unauthorized")
                return

        await ws_manager.connect(websocket)
        try:
            active_char = db.get_active_character()
            remote_st = remote_mgr.get_status(db.get_settings())
            await websocket.send_json(
                {
                    "type": "init_state",
                    "data_epoch": engine.data_epoch,
                    "character_id": active_char["id"],
                    "active_character": active_char,
                    "characters": db.list_character_summaries(engine.typing_state),
                    "status": engine.get_live_status(active_char["id"]),
                    "debug_logs": engine.get_debug_logs(),
                    "remote_url": remote_st["effective_remote_url"],
                    "remote": remote_st,
                }
            )
            while True:
                try:
                    data = json.loads(await websocket.receive_text())
                except ValueError:
                    await websocket.send_json(
                        {"type": "error", "message": "不正な形式のメッセージを受信しました。"}
                    )
                    continue
                if not isinstance(data, dict):
                    continue
                msg_type = data.get("type")
                if msg_type == "ping":
                    await websocket.send_json({"type": "pong"})
                elif msg_type == "send_message":
                    text = str(data.get("text") or "").strip()
                    if not text:
                        continue
                    if engine.is_paused:
                        await websocket.send_json({"type": "error", "message": _PAUSED_MESSAGE})
                        continue
                    if len(text) > MAX_MESSAGE_CHARS:
                        await websocket.send_json(
                            {
                                "type": "error",
                                "message": f"メッセージは{MAX_MESSAGE_CHARS}文字以内で送信してください。",
                            }
                        )
                        continue
                    raw_cid = data.get("character_id") or db.get_active_character()["id"]
                    try:
                        cid = int(raw_cid)
                    except (TypeError, ValueError):
                        cid = 0
                    if not db.get_character(cid):
                        await websocket.send_json(
                            {"type": "error", "message": "送信先のキャラクターが見つかりません。"}
                        )
                        continue
                    await engine.handle_user_message(cid, text)
        except WebSocketDisconnect:
            ws_manager.disconnect(websocket)
        except Exception:
            ws_manager.disconnect(websocket)

    # ------------------------------------------------------------------
    # Bootstrap & Messaging REST API
    # ------------------------------------------------------------------
    @app.get("/api/bootstrap")
    async def get_bootstrap() -> dict[str, Any]:
        active = db.get_active_character()
        characters = db.list_character_summaries(engine.typing_state)
        messages = db.get_messages(active["id"], limit=150)
        settings = db.get_settings()
        schedules = db.get_schedules()
        lore = db.list_lore(active["id"])
        remote_st = remote_mgr.get_status(settings)
        return {
            "active_character": active,
            "characters": characters,
            "messages": messages,
            "settings": settings,
            "schedules": schedules,
            "lore": lore,
            "status": engine.get_live_status(active["id"]),
            "debug_logs": engine.get_debug_logs(),
            "remote_url": remote_st["effective_remote_url"],
            "remote": remote_st,
        }

    @app.get("/api/messages")
    async def get_messages(
        character_id: Optional[int] = Query(default=None),
        limit: int = Query(default=150, ge=1, le=500),
        before_id: Optional[int] = Query(default=None),
        after_id: Optional[int] = Query(default=None),
    ) -> dict[str, Any]:
        cid = character_id or db.get_active_character()["id"]
        messages = db.get_messages(cid, limit=limit, before_id=before_id, after_id=after_id)
        return {"character_id": cid, "messages": messages}

    @app.post("/api/messages")
    async def post_message(req: SendMessageRequest) -> dict[str, Any]:
        cid = req.character_id or db.get_active_character()["id"]
        if not db.get_character(cid):
            raise HTTPException(status_code=404, detail="Character not found")
        if req.stamp is not None and req.stamp not in STAMPS:
            raise HTTPException(status_code=422, detail="このスタンプは使えません。")
        if req.stamp is None and not req.text.strip():
            raise HTTPException(status_code=422, detail="メッセージが空です。")
        msg = await engine.handle_user_message(cid, req.text, stamp=req.stamp)
        return {"message": msg}

    @app.delete("/api/messages")
    async def delete_messages(
        character_id: Optional[int] = Query(default=None),
    ) -> dict[str, Any]:
        cid = character_id or db.get_active_character()["id"]
        await engine.cancel_pending_tasks(character_id=cid)
        stored_names = db.delete_attachments_for_character(cid)
        for sn in stored_names:
            engine.attachment_store.delete_file(sn)
        db.delete_social_events_for_character(cid)
        db.clear_messages(cid)
        await ws_manager.broadcast({"type": "history_cleared", "character_id": cid})
        return {"ok": True, "character_id": cid}

    @app.get("/api/social/events")
    async def get_social_events(
        limit: int = Query(default=40, ge=1, le=200),
    ) -> dict[str, Any]:
        return {"events": db.list_social_events(limit=limit)}

    @app.get("/api/attachments/{attachment_id}")
    async def get_attachment(
        attachment_id: str,
        download: bool = Query(default=False),
    ) -> Any:
        rec = db.get_attachment(attachment_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Attachment not found")
        content = engine.attachment_store.read_text(rec["stored_name"])
        if content is None:
            raise HTTPException(status_code=404, detail="Attachment file missing")
        if download:
            encoded_name = quote(rec["filename"])
            return Response(
                content=content.encode("utf-8"),
                media_type=rec["mime_type"],
                headers={
                    "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"
                },
            )
        ext = Path(rec["filename"]).suffix.lower() or ".txt"
        return {
            "id": rec["id"],
            "character_id": rec["character_id"],
            "message_id": rec["message_id"],
            "filename": rec["filename"],
            "ext": ext,
            "mime_type": rec["mime_type"],
            "size_bytes": rec["size_bytes"],
            "summary": rec["summary"],
            "content": content,
            "created_at": rec["created_at"],
        }

    # ------------------------------------------------------------------
    # Settings & Schedule API
    # ------------------------------------------------------------------
    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        return {"settings": db.get_settings()}

    @app.put("/api/settings")
    async def put_settings(payload: dict[str, Any]) -> dict[str, Any]:
        updated = db.update_settings(payload)
        remote_mgr.sync_keep_awake(updated)
        status = engine.get_live_status()
        await ws_manager.broadcast(
            {"type": "settings_updated", "settings": updated, "status": status}
        )
        remote_keys = (
            "remote_public_url",
            "keep_pc_awake_remote",
            "auto_start_tunnel",
            "cloudflare_tunnel_token",
        )
        if any(k in payload for k in remote_keys):
            await _broadcast_remote_status()
        return {"settings": updated, "status": status}

    @app.get("/api/schedules")
    async def get_schedules() -> dict[str, Any]:
        return {"schedules": db.get_schedules()}

    @app.put("/api/schedules")
    async def put_schedules(payload: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        for slots in payload.values():
            for slot in slots:
                try:
                    start = parse_hhmm_to_minutes(str(slot.get("start") or ""))
                    end = parse_hhmm_to_minutes(str(slot.get("end") or ""))
                except ValueError as exc:
                    raise HTTPException(
                        status_code=400, detail="時刻は 05:00〜29:00 の HH:MM 形式で入力してください。"
                    ) from exc
                if start >= end:
                    raise HTTPException(
                        status_code=400, detail="終了時刻は開始時刻より後にしてください。"
                    )
        updated = db.update_schedules(payload)
        status = engine.get_live_status()
        await ws_manager.broadcast(
            {"type": "schedules_updated", "schedules": updated, "status": status}
        )
        return {"schedules": updated, "status": status}

    @app.post("/api/schedules/reset")
    async def reset_schedules() -> dict[str, Any]:
        updated = db.reset_schedules()
        status = engine.get_live_status()
        await ws_manager.broadcast(
            {"type": "schedules_updated", "schedules": updated, "status": status}
        )
        return {"schedules": updated, "status": status}

    @app.get("/api/schedule/status")
    async def get_schedule_status(
        character_id: Optional[int] = Query(default=None),
    ) -> dict[str, Any]:
        return {"status": engine.get_live_status(character_id)}

    # ------------------------------------------------------------------
    # Characters API
    # ------------------------------------------------------------------
    @app.get("/api/characters")
    async def list_characters() -> dict[str, Any]:
        return {
            "characters": db.list_character_summaries(engine.typing_state),
            "active_character": db.get_active_character(),
        }

    @app.post("/api/characters")
    async def create_character(req: CharacterPayload) -> dict[str, Any]:
        char = db.create_character(req.model_dump())
        await ws_manager.broadcast({"type": "characters_updated"})
        return {"character": char}

    @app.put("/api/characters/{character_id}")
    async def update_character(
        character_id: int, req: CharacterPayload
    ) -> dict[str, Any]:
        # Only touch fields the client actually sent; clients may omit ones they do not edit.
        char = db.update_character(character_id, req.model_dump(exclude_unset=True))
        if not char:
            raise HTTPException(status_code=404, detail="Character not found")
        await ws_manager.broadcast({"type": "characters_updated", "character": char})
        return {"character": char}

    @app.patch("/api/characters/{character_id}/flags")
    async def patch_character_flags(
        character_id: int, req: CharacterFlagsPayload
    ) -> dict[str, Any]:
        patch = {k: v for k, v in req.model_dump().items() if v is not None}
        char = db.update_character_flags(character_id, patch)
        if not char:
            raise HTTPException(status_code=404, detail="Character not found")
        await ws_manager.broadcast({"type": "characters_updated", "character": char})
        return {"character": char}

    @app.post("/api/characters/{character_id}/seen")
    async def mark_character_seen(character_id: int) -> dict[str, Any]:
        if not db.get_character(character_id):
            raise HTTPException(status_code=404, detail="Character not found")
        await engine.mark_character_seen(character_id)
        return {"ok": True, "character_id": character_id, "unread_count": 0}

    @app.post("/api/characters/{character_id}/activate")
    async def activate_character(character_id: int) -> dict[str, Any]:
        char = db.set_active_character(character_id)
        if not char:
            raise HTTPException(status_code=404, detail="Character not found")
        await engine.mark_character_seen(character_id)
        messages = db.get_messages(character_id, limit=150)
        lore = db.list_lore(character_id)
        status = engine.get_live_status(character_id)
        await ws_manager.broadcast(
            {"type": "character_activated", "character": char, "status": status}
        )
        return {
            "character": char,
            "messages": messages,
            "lore": lore,
            "status": status,
        }

    @app.get("/api/presets")
    async def list_presets() -> dict[str, Any]:
        presets = [
            {
                "index": idx,
                "name": p["character"]["name"],
                "subtitle": p["character"].get("subtitle", ""),
                "avatar_text": p["character"].get("avatar_text", ""),
                "avatar_color": p["character"].get("avatar_color", "#2391A6"),
                "group_tag": p["character"].get("group_tag", "友だち"),
                "relationship_stage": p["character"].get("relationship_stage", ""),
            }
            for idx, p in enumerate(PRESET_CHARACTERS)
        ]
        return {"presets": presets}

    @app.post("/api/presets/{preset_index}")
    async def import_preset(preset_index: int) -> dict[str, Any]:
        char = db.add_preset_character(preset_index, activate=False)
        if not char:
            raise HTTPException(status_code=404, detail="Preset not found")
        await ws_manager.broadcast({"type": "characters_updated", "character": char})
        return {"character": char}

    @app.delete("/api/characters/{character_id}")
    async def delete_character(character_id: int) -> dict[str, Any]:
        await engine.cancel_pending_tasks(character_id=character_id)
        # Rows disappear through ON DELETE CASCADE, so remember the files beforehand.
        stored_names = [
            a["stored_name"] for a in db.list_attachments_for_character(character_id)
        ]
        ok = db.delete_character(character_id)
        if not ok:
            raise HTTPException(
                status_code=400, detail="Cannot delete the last remaining or missing character"
            )
        for sn in stored_names:
            engine.attachment_store.delete_file(sn)
        if db.get_settings().get("boost_character_id") == character_id:
            await engine.stop_boost()
        await ws_manager.broadcast({"type": "characters_updated"})
        return {"ok": True, "active_character": db.get_active_character()}

    @app.post("/api/groups")
    async def create_group(req: CreateGroupPayload) -> dict[str, Any]:
        try:
            group = db.create_group(req.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        await ws_manager.broadcast({"type": "characters_updated", "character": group})
        return {"character": group}

    @app.put("/api/groups/{group_id}/members")
    async def update_group_members(
        group_id: int, req: UpdateGroupMembersPayload
    ) -> dict[str, Any]:
        patch = {
            k: v
            for k, v in req.model_dump().items()
            if k != "member_ids" and v is not None
        }
        try:
            group = db.update_group_members(group_id, req.member_ids, patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not group:
            raise HTTPException(status_code=404, detail="Group not found")
        await ws_manager.broadcast({"type": "characters_updated", "character": group})
        return {"character": group}

    # ------------------------------------------------------------------
    # Lore / Hybrid RAG API
    # ------------------------------------------------------------------
    @app.get("/api/lore")
    async def list_lore(
        character_id: Optional[int] = Query(default=None),
    ) -> dict[str, Any]:
        cid = character_id or db.get_active_character()["id"]
        return {"character_id": cid, "lore": db.list_lore(cid)}

    @app.post("/api/lore")
    async def create_lore(req: LorePayload) -> dict[str, Any]:
        if not db.get_character(req.character_id):
            raise HTTPException(status_code=404, detail="Character not found")
        entry = db.create_lore(req.model_dump())
        return {"entry": entry}

    @app.put("/api/lore/{lore_id}")
    async def update_lore(lore_id: int, req: LorePayload) -> dict[str, Any]:
        entry = db.update_lore(lore_id, req.model_dump())
        if not entry:
            raise HTTPException(status_code=404, detail="Lore entry not found")
        return {"entry": entry}

    @app.delete("/api/lore/{lore_id}")
    async def delete_lore(lore_id: int) -> dict[str, Any]:
        if not db.delete_lore(lore_id):
            raise HTTPException(status_code=404, detail="Lore entry not found")
        return {"ok": True}

    @app.post("/api/lore/search")
    async def search_lore(req: LoreSearchRequest) -> dict[str, Any]:
        entries = db.list_lore(req.character_id)
        settings = db.get_settings()
        hits = await retrieve_lore(
            req.query, entries, settings, llm_client=llm_client, db=db
        )
        return {"hits": hits}

    # ------------------------------------------------------------------
    # World Pack Store & Auto-Installer API
    # ------------------------------------------------------------------
    @app.get("/api/worlds/catalog")
    async def get_worlds_catalog(
        q: str = Query(default=""),
        lang: str = Query(default="all"),
        repo_url: Optional[str] = Query(default=None),
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        settings = db.get_settings()
        eff_url = (repo_url or settings.get("world_repo_url") or DEFAULT_WORLD_REPO_URL).strip()
        try:
            catalog = await world_store.fetch_catalog(eff_url, force_refresh=refresh)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Failed to fetch world catalog: {exc}")
        filtered = world_store.search_catalog(catalog, query=q, lang=lang)
        installed_names = sorted({c["name"] for c in db.list_characters()})
        return {
            "repo_url": eff_url,
            "installed_names": installed_names,
            **filtered,
        }

    @app.post("/api/worlds/install")
    async def install_world_item(req: WorldInstallRequest) -> dict[str, Any]:
        settings = db.get_settings()
        eff_url = (req.repo_url or settings.get("world_repo_url") or DEFAULT_WORLD_REPO_URL).strip()
        try:
            result = await world_store.install_item(
                repo_url=eff_url,
                item_type=req.item_type,
                item_path=req.path,
                db=db,
                force_refresh=req.refresh,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Failed to install world pack: {exc}")

        await ws_manager.broadcast(
            {
                "type": "characters_updated",
                "characters": db.list_character_summaries(engine.typing_state),
            }
        )
        return {
            **result,
            "characters": db.list_character_summaries(engine.typing_state),
        }

    @app.get("/api/worlds/installed")
    async def get_installed_worlds() -> dict[str, Any]:
        return {"worlds": world_store.list_installed()}

    @app.post("/api/worlds/rescan")
    async def rescan_worlds() -> dict[str, Any]:
        res = world_store.rescan_local_worlds(db)
        await ws_manager.broadcast(
            {
                "type": "characters_updated",
                "characters": db.list_character_summaries(engine.typing_state),
            }
        )
        return {
            **res,
            "characters": db.list_character_summaries(engine.typing_state),
        }

    # ------------------------------------------------------------------
    # LLM & Debug API
    # ------------------------------------------------------------------
    @app.post("/api/llm/test")
    async def test_llm_connection() -> dict[str, Any]:
        settings = db.get_settings()
        return await llm_client.test_connection(settings)

    @app.post("/api/debug/proactive")
    async def trigger_proactive_debug(req: ProactiveTriggerRequest) -> dict[str, Any]:
        return await engine.trigger_proactive_now(
            character_id=req.character_id, mode=req.mode
        )

    @app.post("/api/boost/start")
    async def start_boost(req: BoostStartRequest) -> dict[str, Any]:
        return await engine.start_boost(
            duration_minutes=req.duration_minutes,
            character_id=req.character_id,
            interval_minutes=req.interval_minutes,
            fire_immediately=req.fire_immediately,
        )

    @app.post("/api/boost/stop")
    async def stop_boost() -> dict[str, Any]:
        return await engine.stop_boost()

    @app.get("/api/debug/logs")
    async def get_debug_logs() -> dict[str, Any]:
        return {"logs": engine.get_debug_logs()}

    # ------------------------------------------------------------------
    # Pairing, Device Auth & Remote Access API
    # ------------------------------------------------------------------
    @app.get("/api/health")
    async def get_health() -> dict[str, Any]:
        settings = db.get_settings()
        return {
            "ok": True,
            "auth_required": bool(settings.get("require_auth_remote", True)),
        }

    @app.post("/api/pair/create")
    async def create_pairing() -> dict[str, Any]:
        settings = db.get_settings()
        remote_st = remote_mgr.get_status(settings)
        sess = pairing_mgr.create_session(ttl_seconds=300)
        params: dict[str, str] = {
            "lan": remote_st["lan_url"],
            "code": sess["code"],
            "secret": sess["secret"],
        }
        if remote_st["effective_remote_url"]:
            params["remote"] = remote_st["effective_remote_url"]
        pair_url = f"orcatalk://pair?{urlencode(params)}"
        qr_b64 = base64.b64encode(
            render_qr_png_bytes(pair_url, box_size=8, border=3)
        ).decode("ascii")
        return {
            "code": sess["code"],
            "secret": sess["secret"],
            "expires_in": sess["expires_in"],
            "pair_url": pair_url,
            "qr_png_base64": qr_b64,
            "lan_url": remote_st["lan_url"],
            "remote_url": remote_st["effective_remote_url"],
        }

    @app.post("/api/pair/claim")
    async def claim_pairing(req: PairClaimRequest) -> dict[str, Any]:
        try:
            claimed = pairing_mgr.claim_session(
                code=req.code,
                device_name=req.device_name,
                secret=req.secret,
            )
            return claimed
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/pair/quick-claim")
    async def quick_claim_pairing(
        request: Request, req: QuickPairClaimRequest
    ) -> dict[str, Any]:
        client_host = request.client.host if request.client else None
        if not is_private_lan_request(client_host, request.headers):
            raise HTTPException(
                status_code=403,
                detail="ワンタップ接続は自宅Wi-Fi(LAN)内のみ利用できます。外出先はQR/コードを使用してください。",
            )
        try:
            claimed = pairing_mgr.claim_latest_session(device_name=req.device_name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        remote_st = remote_mgr.get_status(db.get_settings())
        return {
            **claimed,
            "lan_url": remote_st["lan_url"],
            "remote_url": remote_st["effective_remote_url"],
        }

    @app.get("/api/pair/devices")
    async def list_paired_devices() -> dict[str, Any]:
        return {"devices": db.list_paired_devices()}

    @app.delete("/api/pair/devices/{device_id}")
    async def revoke_paired_device(device_id: int) -> dict[str, Any]:
        ok = db.revoke_paired_device(device_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Device not found")
        return {"ok": True}

    @app.get("/api/remote/status")
    async def get_remote_status() -> dict[str, Any]:
        return {"remote": remote_mgr.get_status(db.get_settings())}

    @app.post("/api/remote/tunnel/start")
    async def start_remote_tunnel() -> dict[str, Any]:
        cfg = db.get_settings()
        res = await remote_mgr.start_cloudflare_tunnel(cfg)
        st = remote_mgr.get_status(cfg)
        if res.get("ok"):
            await _broadcast_remote_status()
        return {**res, "remote": st}

    @app.post("/api/remote/tunnel/stop")
    async def stop_remote_tunnel() -> dict[str, Any]:
        await remote_mgr.stop_cloudflare_tunnel()
        st = remote_mgr.get_status(db.get_settings())
        await _broadcast_remote_status()
        return {"ok": True, "remote": st}

    for router in build_feature_routers(
        FeatureContext(db=db, engine=engine, ws_manager=ws_manager, world_store=world_store)
    ):
        app.include_router(router)

    # ------------------------------------------------------------------
    # Frontend & PWA Static Serving
    # ------------------------------------------------------------------
    if FRONTEND_DIR.exists():
        app.mount("/css", StaticFiles(directory=FRONTEND_DIR / "css"), name="css")
        app.mount("/js", StaticFiles(directory=FRONTEND_DIR / "js"), name="js")
        app.mount("/stamps", StaticFiles(directory=FRONTEND_DIR / "stamps"), name="stamps")
        app.mount("/icons", StaticFiles(directory=FRONTEND_DIR / "icons"), name="icons")

        @app.get("/")
        async def serve_index() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

        @app.get("/manifest.json")
        async def serve_manifest() -> FileResponse:
            return FileResponse(
                FRONTEND_DIR / "manifest.json",
                media_type="application/manifest+json",
            )

        @app.get("/sw.js")
        async def serve_sw() -> FileResponse:
            return FileResponse(
                FRONTEND_DIR / "sw.js",
                media_type="application/javascript",
            )

    return app


app = create_app()
