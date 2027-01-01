from fwapp.config import OPENROUTER_BASE_URL, OPENROUTER_DEFAULT_MODEL, load_settings


def test_openrouter_defaults_and_api_key_precedence(monkeypatch, tmp_path):
    monkeypatch.setenv("SOROUSH_BOT_TOKEN", "test-soroush-token")
    monkeypatch.setenv("OPENROUTER_API_KEY", "openrouter-key")
    monkeypatch.setenv("AI_API_KEY", "legacy-key")
    monkeypatch.delenv("AI_BASE_URL", raising=False)
    monkeypatch.delenv("AI_MODEL", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "fwapp.sqlite3"))
    monkeypatch.delenv("DATABASE_URL", raising=False)

    settings = load_settings()

    assert settings.ai_api_key == "openrouter-key"
    assert settings.ai_base_url == OPENROUTER_BASE_URL
    assert settings.ai_model == OPENROUTER_DEFAULT_MODEL


def test_legacy_ai_api_key_is_still_supported(monkeypatch, tmp_path):
    monkeypatch.setenv("SOROUSH_BOT_TOKEN", "test-soroush-token")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("AI_API_KEY", "legacy-key")
    monkeypatch.setenv("AI_BASE_URL", "https://custom.example/v1/")
    monkeypatch.setenv("AI_MODEL", "custom-model")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "fwapp.sqlite3"))
    monkeypatch.delenv("DATABASE_URL", raising=False)

    settings = load_settings()

    assert settings.ai_api_key == "legacy-key"
    assert settings.ai_base_url == "https://custom.example/v1"
    assert settings.ai_model == "custom-model"
