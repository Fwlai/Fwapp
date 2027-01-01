from fwapp.config import GROQ_BASE_URL, GROQ_DEFAULT_MODELS, load_settings


def test_groq_defaults_and_ai_api_key(monkeypatch, tmp_path):
    monkeypatch.setenv("SOROUSH_BOT_TOKEN", "test-soroush-token")
    monkeypatch.setenv("AI_API_KEY", "groq-key")
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    monkeypatch.delenv("AI_MODELS", raising=False)
    monkeypatch.delenv("DEFAULT_AI_MODEL", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "fwapp.sqlite3"))
    monkeypatch.delenv("DATABASE_URL", raising=False)

    settings = load_settings()

    assert settings.ai_api_key == "groq-key"
    assert settings.ai_base_url == GROQ_BASE_URL
    assert settings.ai_model == GROQ_DEFAULT_MODELS[0]
    assert settings.ai_models == GROQ_DEFAULT_MODELS


def test_groq_environment_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("SOROUSH_BOT_TOKEN", "test-soroush-token")
    monkeypatch.setenv("AI_API_KEY", "groq-key")
    monkeypatch.setenv("AI_BASE_URL", "https://custom.example/v1/")
    monkeypatch.setenv("AI_MODELS", "model-a, model-b")
    monkeypatch.setenv("DEFAULT_AI_MODEL", "model-b")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "fwapp.sqlite3"))
    monkeypatch.delenv("DATABASE_URL", raising=False)

    settings = load_settings()

    assert settings.ai_api_key == "groq-key"
    assert settings.ai_base_url == "https://custom.example/v1"
    assert settings.ai_model == "model-b"
    assert settings.ai_models == ("model-a", "model-b")
