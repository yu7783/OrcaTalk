"""Reactions to messages, and the list of stamps."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.features import FeatureContext
from backend.stamps import REACTIONS, STAMPS, USER_REACTOR


class ReactionRequest(BaseModel):
    emoji: str


def build_router(ctx: FeatureContext) -> APIRouter:
    router = APIRouter()

    async def react(message_id: int, emoji: str) -> dict[str, Any]:
        message = ctx.db.get_message(message_id)
        if message is None:
            raise HTTPException(status_code=404, detail="このメッセージはもうありません。")
        if message["role"] != "assistant":
            raise HTTPException(status_code=422, detail="キャラの発言にだけリアクションできます。")
        return {"reactions": await ctx.engine.react(message, USER_REACTOR, emoji)}

    @router.get("/api/stamps")
    def list_stamps() -> dict[str, Any]:
        return {"stamps": [{"id": k, "label": v} for k, v in STAMPS.items()], "reactions": list(REACTIONS)}

    @router.put("/api/messages/{message_id}/reaction")
    async def put_reaction(message_id: int, req: ReactionRequest) -> dict[str, Any]:
        if req.emoji not in REACTIONS:
            raise HTTPException(status_code=422, detail="使えないリアクションです。")
        return await react(message_id, req.emoji)

    @router.delete("/api/messages/{message_id}/reaction")
    async def delete_reaction(message_id: int) -> dict[str, Any]:
        return await react(message_id, "")

    return router
