"""Checks and headers that apply to every request, and plain error replies."""

import logging

import redis
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.settings import get_settings

log = logging.getLogger("app")

# Room for one 25 MB file and the form around it. Everything else we accept is small.
UPLOAD_PATH, MAX_UPLOAD_BODY, MAX_BODY = "/api/documents", 25_100_000, 64_000
TOO_LARGE = "This is too large to send."

READ_METHODS = {"GET", "HEAD", "OPTIONS"}


class RequestGuard:
    """Blocks writes that did not come from our own pages, and sets headers on every reply."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.origins = get_settings().allowed_origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("Cache-Control", "no-store")
                headers["X-Content-Type-Options"] = "nosniff"
            await send(message)

        headers = Headers(scope=scope)
        ours = headers.get("origin") in self.origins and headers.get("x-requested-with") == "rag"
        if scope["method"] not in READ_METHODS and not ours:
            reply = JSONResponse({"detail": "This request was blocked."}, 403)
            await reply(scope, receive, send_with_headers)
            return

        most = MAX_UPLOAD_BODY if scope["path"] == UPLOAD_PATH else MAX_BODY
        declared = headers.get("content-length", "0")
        if not declared.isdecimal() or int(declared) > most:
            await JSONResponse({"detail": TOO_LARGE}, 413)(scope, receive, send_with_headers)
            return
        received = 0

        async def receive_up_to_most() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > most:
                raise HTTPException(413, TOO_LARGE)
            return message

        await self.app(scope, receive_up_to_most, send_with_headers)


def add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    def invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        # The default reply repeats the input, which can include a password or a question.
        problems = [
            {"field": ".".join(str(part) for part in item["loc"][1:]), "problem": item["msg"]}
            for item in error.errors()
        ]
        return JSONResponse({"detail": "Please check what you entered.", "fields": problems}, 422)

    @app.exception_handler(redis.RedisError)
    def store_down(_: Request, error: redis.RedisError) -> JSONResponse:
        log.error("redis unavailable: %s", type(error).__name__)
        return JSONResponse({"detail": "Something is unavailable. Try again shortly."}, 503)

    @app.exception_handler(Exception)
    def unexpected(request: Request, error: Exception) -> JSONResponse:
        log.error("unexpected %s in %s", type(error).__name__, request.scope.get("path"))
        return JSONResponse({"detail": "Something went wrong. Please try again."}, 500)
