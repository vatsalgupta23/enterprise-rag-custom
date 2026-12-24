"""Creates the API application."""

from fastapi import APIRouter, FastAPI

from app.auth.routes import router as auth
from app.http import RequestGuard, add_error_handlers
from app.settings import get_settings

health = APIRouter(tags=["health"])


@health.get("/health")
def read_health() -> dict[str, str]:
    return {"status": "ok"}


def create_app() -> FastAPI:
    settings = get_settings()
    docs = None if settings.is_production else "/api/docs"
    schema = None if settings.is_production else "/api/openapi.json"
    app = FastAPI(title="Document assistant", docs_url=docs, redoc_url=None, openapi_url=schema)
    app.add_middleware(RequestGuard)
    add_error_handlers(app)
    for router in (health, auth):
        app.include_router(router, prefix="/api")
    return app
