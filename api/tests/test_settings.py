import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.settings import Settings

PRODUCTION = {
    "environment": "production",
    "session_secret": "x" * 32,
    "database_url": "postgresql://rag_app:secret@db/rag",
    "redis_url": "redis://redis:6379/0",
    "ai_mode": "live",
    "web_origin": "https://rag.example.test",
    "gemini_api_key": "a-key",
}


def test_production_accepts_complete_settings() -> None:
    assert Settings(_env_file=None, **PRODUCTION).environment == "production"


@pytest.mark.parametrize("secret", ["", "short"])
def test_production_requires_secrets(secret: str) -> None:
    with pytest.raises(ValidationError, match="SESSION_SECRET"):
        Settings(_env_file=None, **{**PRODUCTION, "session_secret": secret})


@pytest.mark.parametrize("name", ["database_url", "redis_url"])
def test_production_requires_service_addresses(name: str) -> None:
    with pytest.raises(ValidationError, match=name.upper()):
        Settings(_env_file=None, **{**PRODUCTION, name: ""})


@pytest.mark.parametrize("mode", ["fake", "record", "replay"])
def test_production_rejects_fake_ai(mode: str) -> None:
    with pytest.raises(ValidationError, match="AI_MODE"):
        Settings(_env_file=None, **{**PRODUCTION, "ai_mode": mode})


def test_secret_is_not_printed() -> None:
    assert "x" * 32 not in repr(Settings(_env_file=None, **PRODUCTION))


def test_health(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_production_requires_https_origin() -> None:
    with pytest.raises(ValidationError, match="WEB_ORIGIN"):
        Settings(_env_file=None, **{**PRODUCTION, "web_origin": "http://example.test"})


def test_a_key_left_empty_in_the_env_file_counts_as_no_key(tmp_path, monkeypatch):
    for name in ("GEMINI_API_KEY", "VOYAGE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("GEMINI_API_KEY=\nVOYAGE_API_KEY=\n")
    settings = Settings(_env_file=tmp_path / ".env")
    assert settings.gemini_api_key is None
    assert settings.voyage_api_key is None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("session_secret", "local-only-session-secret-change-me-please"),
        ("database_url", "postgresql://rag_app:local-only-app@db/rag"),
    ],
)
def test_production_refuses_the_example_secrets(name: str, value: str) -> None:
    with pytest.raises(ValidationError, match=f"{name.upper()} is the public example"):
        Settings(_env_file=None, **{**PRODUCTION, name: value})


def test_production_requires_a_gemini_key() -> None:
    with pytest.raises(ValidationError, match="GEMINI_API_KEY"):
        Settings(_env_file=None, **{**PRODUCTION, "gemini_api_key": None})
