"""Creates the API application."""

from fastapi import APIRouter, FastAPI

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
    app.include_router(health, prefix="/api")
    return app
