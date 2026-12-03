"""Hybrid RAG retriever for character background lore and memories."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Optional

import numpy as np

_PUNCT_RE = re.compile(r"[\s\u3000、。,.!?！？「」『』（）()\[\]【】・:：;；/\\\-_~〜'’]+")
_WORD_RE = re.compile(r"[a-z0-9]+")
_DASH_RE = re.compile(r"[―–—−]")
_TITLE_SPLIT_RE = re.compile(r"[・（）()／/、，,\s「」『』]+")
_DATA_SEARCH_RE = re.compile(r"\[(?:DATA_SEARCH|SEARCH)\s*:\s*([^\]]+)\]", re.IGNORECASE)


def _kata_to_hira(text: str) -> str:
    """Fold Japanese katakana (ァ-ヶ) to hiragana (ぁ-ゖ) and unify long vowel dashes."""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return _DASH_RE.sub("ー", "".join(out))


def _normalize(text: str) -> str:
    return _PUNCT_RE.sub("", _kata_to_hira(text.lower())).strip()


def extract_ngrams(text: str) -> Counter[str]:
    """Generate Japanese-friendly character bigrams/trigrams plus alphanumeric tokens."""
    tokens: Counter[str] = Counter()
    lowered = text.lower()
    for word in _WORD_RE.findall(lowered):
        if len(word) >= 2:
            tokens[word] += 1

    compact = _normalize(text)
    if not compact:
        return tokens
    if len(compact) == 1:
        tokens[compact] += 1
        return tokens

    for i in range(len(compact) - 1):
        tokens[compact[i : i + 2]] += 1
    for i in range(len(compact) - 2):
        tokens[compact[i : i + 3]] += 1
    return tokens


def _cosine_counter(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    common = set(a.keys()) & set(b.keys())
    if not common:
        return 0.0
    dot = sum(a[k] * b[k] for k in common)
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _cosine_vec(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom == 0.0:
        return 0.0
    return max(0.0, float(np.dot(va, vb) / denom))


def compute_lexical_scores(query: str, entries: list[dict[str, Any]]) -> dict[int, tuple[float, list[str]]]:
    """Compute keyword + n-gram similarity scores for lore entries."""
    q_norm = _normalize(query)
    q_grams = extract_ngrams(query)
    scores: dict[int, tuple[float, list[str]]] = {}

    for entry in entries:
        entry_id = int(entry["id"])
        title = entry.get("title", "")
        keywords_raw = entry.get("keywords", "")
        content = entry.get("content", "")

        matched_keywords: list[str] = []
        seen_norms: set[str] = set()
        kw_raw_score = 0.0

        explicit_kws = [
            k.strip()
            for k in re.split(r"[,、，\s]+", keywords_raw)
            if k.strip()
        ]
        for kw in explicit_kws:
            kw_norm = _normalize(kw)
            if not kw_norm or kw_norm in seen_norms:
                continue
            seen_norms.add(kw_norm)
            if kw_norm in q_norm:
                matched_keywords.append(kw)
                if len(kw_norm) >= 3:
                    kw_raw_score += 0.50
                elif len(kw_norm) == 2:
                    kw_raw_score += 0.36
                else:
                    kw_raw_score += 0.18

        if title:
            title_parts = [title.strip()] + [
                p.strip() for p in _TITLE_SPLIT_RE.split(title) if p.strip()
            ]
            for part in title_parts:
                p_norm = _normalize(part)
                if len(p_norm) < 2 or p_norm in seen_norms:
                    continue
                seen_norms.add(p_norm)
                if p_norm in q_norm:
                    matched_keywords.append(part)
                    kw_raw_score += 0.50 if len(p_norm) >= 3 else 0.36

        kw_score = min(1.0, kw_raw_score)
        doc_text = f"{title} {keywords_raw} {content}"
        doc_grams = extract_ngrams(doc_text)
        ngram_sim = _cosine_counter(q_grams, doc_grams)

        # Blend exact kana-invariant Japanese keyword matches with n-gram similarity
        lexical = min(1.0, kw_score * 0.68 + ngram_sim * 0.90)
        scores[entry_id] = (lexical, matched_keywords)

    return scores


async def retrieve_lore(
    query: str,
    entries: list[dict[str, Any]],
    settings: dict[str, Any],
    llm_client: Any = None,
    db: Any = None,
    *,
    max_per_owner: Optional[int] = None,
) -> list[dict[str, Any]]:
    """Retrieve relevant character lore entries via Hybrid RAG (lexical + optional embeddings)."""
    if not settings.get("rag_enabled", True):
        return []

    enabled_entries = [e for e in entries if e.get("enabled", True)]
    if not enabled_entries:
        return []

    results: list[dict[str, Any]] = []
    always_entries = [e for e in enabled_entries if e.get("always_include")]
    searchable_entries = [e for e in enabled_entries if not e.get("always_include")]

    for entry in always_entries:
        item: dict[str, Any] = {
            "id": entry["id"],
            "title": entry["title"],
            "category": entry.get("category", "背景設定"),
            "content": entry["content"],
            "rag_type": entry.get("rag_type", "character_rag"),
            "score": 1.0,
            "reason": "常時参照",
            "always_include": True,
        }
        if entry.get("_owner_name"):
            item["owner_name"] = entry["_owner_name"]
        results.append(item)

    clean_query = (query or "").strip()
    if not searchable_entries or not clean_query:
        return results

    lex_scores = compute_lexical_scores(clean_query, searchable_entries)

    # Optional dense embedding boost via llama-server /v1/embeddings
    query_vec: Optional[list[float]] = None
    if settings.get("rag_use_embeddings") and llm_client is not None:
        query_vec = await llm_client.get_embedding(clean_query, settings)

    min_score = float(settings.get("rag_min_score", 0.18))
    top_k = max(1, int(settings.get("rag_top_k", 3)))

    scored_candidates: list[dict[str, Any]] = []
    for entry in searchable_entries:
        entry_id = int(entry["id"])
        lex_score, matched_kws = lex_scores.get(entry_id, (0.0, []))

        vec_score = 0.0
        used_vec = False
        if query_vec is not None and llm_client is not None:
            entry_vec = entry.get("embedding")
            if entry_vec is None:
                doc_text = f"{entry.get('title', '')}\n{entry.get('keywords', '')}\n{entry.get('content', '')}"
                entry_vec = await llm_client.get_embedding(doc_text, settings)
                if entry_vec is not None and db is not None:
                    db.update_lore_embedding(entry_id, entry_vec)
            if entry_vec is not None:
                vec_score = _cosine_vec(query_vec, entry_vec)
                used_vec = True

        base_score = (lex_score * 0.55 + vec_score * 0.45) if used_vec else lex_score
        priority = max(1, min(10, int(entry.get("priority", 5))))
        priority_mult = 0.85 + (priority / 10.0) * 0.30
        final_score = round(base_score * priority_mult, 4)

        if final_score >= min_score:
            reasons: list[str] = []
            if matched_kws:
                reasons.append(f"KW:{','.join(matched_kws[:3])}")
            if used_vec:
                reasons.append(f"Vec:{vec_score:.2f}")
            if not reasons:
                reasons.append("文脈類似")
            cand: dict[str, Any] = {
                "id": entry_id,
                "title": entry["title"],
                "category": entry.get("category", "背景設定"),
                "content": entry["content"],
                "rag_type": entry.get("rag_type", "character_rag"),
                "score": final_score,
                "reason": " / ".join(reasons),
                "always_include": False,
            }
            if entry.get("_owner_name"):
                cand["owner_name"] = entry["_owner_name"]
            scored_candidates.append(cand)

    scored_candidates.sort(key=lambda x: x["score"], reverse=True)
    if max_per_owner is not None and max_per_owner > 0:
        owner_counts: dict[str, int] = {}
        selected: list[dict[str, Any]] = []
        for cand in scored_candidates:
            owner_key = str(cand.get("owner_name") or "__group__")
            if owner_counts.get(owner_key, 0) >= max_per_owner:
                continue
            owner_counts[owner_key] = owner_counts.get(owner_key, 0) + 1
            selected.append(cand)
            if len(selected) >= top_k:
                break
        results.extend(selected)
    else:
        results.extend(scored_candidates[:top_k])
    return results


def extract_data_rag_queries(text: str) -> list[str]:
    """Extract autonomous ``[DATA_SEARCH: ...]`` queries emitted by the model."""
    queries: list[str] = []
    for m in _DATA_SEARCH_RE.finditer(text or ""):
        q = m.group(1).strip()
        if q and q not in queries:
            queries.append(q)
    return queries


def strip_data_rag_directives(text: str) -> str:
    """Remove any internal ``[DATA_SEARCH: ...]`` tags from user-visible text."""
    return _DATA_SEARCH_RE.sub("", text or "").strip()


async def search_data_rag(
    query: str,
    entries: list[dict[str, Any]],
    settings: dict[str, Any],
    llm_client: Any = None,
    db: Any = None,
) -> list[dict[str, Any]]:
    """Search only ``data_rag`` entries (world lore, facts, items, locations)."""
    if not settings.get("data_rag_enabled", True):
        return []
    data_entries = [e for e in entries if e.get("rag_type", "character_rag") == "data_rag"]
    if not data_entries:
        return []
    return await retrieve_lore(
        query,
        data_entries,
        settings,
        llm_client=llm_client,
        db=db,
    )


async def retrieve_dual_rag(
    query: str,
    entries: list[dict[str, Any]],
    settings: dict[str, Any],
    llm_client: Any = None,
    db: Any = None,
    *,
    max_per_owner: Optional[int] = None,
) -> dict[str, list[dict[str, Any]]]:
    """Retrieve separated ``character_rag`` (persona/tone) and ``data_rag`` (world facts)."""
    char_entries = [e for e in entries if e.get("rag_type", "character_rag") != "data_rag"]
    data_entries = [e for e in entries if e.get("rag_type", "character_rag") == "data_rag"]

    char_hits = await retrieve_lore(
        query,
        char_entries,
        settings,
        llm_client=llm_client,
        db=db,
        max_per_owner=max_per_owner,
    )
    data_hits: list[dict[str, Any]] = []
    if settings.get("data_rag_enabled", True) and data_entries:
        data_hits = await retrieve_lore(
            query,
            data_entries,
            settings,
            llm_client=llm_client,
            db=db,
            max_per_owner=None,
        )
    return {
        "character_rag": char_hits,
        "data_rag": data_hits,
    }
