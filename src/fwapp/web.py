import hashlib
import hmac
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from aiosplus.types import Update
from aiosplus.utils import SimpleWebhookHandler

from fwapp.__main__ import WELCOME, create_runtime
from fwapp.startup import WakeGate


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings, bot, dispatcher = await create_runtime()
    base_url = (os.getenv("WEBHOOK_BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip()
    if not base_url:
        await bot.close_session()
        raise RuntimeError("Set WEBHOOK_BASE_URL or deploy on Render with RENDER_EXTERNAL_URL")

    webhook_secret = hashlib.sha256(
        (settings.soroush_bot_token + ":fwapp-webhook").encode("utf-8")
    ).hexdigest()
    webhook_url = f"{base_url.rstrip('/')}/webhook/{webhook_secret}"
    if not await bot.set_webhook(url=webhook_url, drop_pending_updates=False):
        await bot.close_session()
        raise RuntimeError("Soroush Plus rejected the Fwapp webhook configuration")

    app.state.bot = bot
    app.state.webhook_handler = SimpleWebhookHandler(dispatcher=dispatcher, bot=bot)
    app.state.wake_gate = WakeGate(
        WELCOME,
        grace_seconds=float(os.getenv("WAKE_GRACE_SECONDS", "30")),
    )
    app.state.webhook_secret = webhook_secret
    try:
        yield
    finally:
        await bot.close_session()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhook/{secret}")
async def handle_webhook(secret: str, request: Request) -> JSONResponse:
    if not hmac.compare_digest(secret, request.app.state.webhook_secret):
        raise HTTPException(status_code=404, detail="Not found")

    raw_update: dict[str, Any] = await request.json()
    bot = request.app.state.bot
    update = Update.model_validate(raw_update).as_bot(bot)
    if update.event:
        update.event.as_bot(bot)

    if await request.app.state.wake_gate.discard_if_waking(update, bot):
        return JSONResponse({"ok": True, "discarded": True})

    await request.app.state.webhook_handler.feed_raw_update(raw_update)
    return JSONResponse({"ok": True})
