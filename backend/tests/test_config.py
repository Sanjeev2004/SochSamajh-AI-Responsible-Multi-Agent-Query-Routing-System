from __future__ import annotations

import core.config as config_module
from core.config import Settings


def _clear_settings_env(monkeypatch) -> None:
    for name in (
        "LLM_PROVIDER",
        "ENABLE_LLM",
        "ENABLE_RETRIEVER",
        "ENABLE_SEMANTIC_ROUTER",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "OPENAI_BASE_URL",
        "GROQ_API_KEY",
        "GROQ_MODEL",
        "GROQ_BASE_URL",
        "NVIDIA_API_KEY",
        "NVIDIA_MODEL",
        "NVIDIA_BASE_URL",
        "BACKEND_CORS_ORIGINS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_groq_provider_uses_groq_key_model_and_base_url(monkeypatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test-key")
    monkeypatch.setenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)

    settings = Settings(_env_file=None)

    assert settings.llm_provider == "groq"
    assert settings.openai_api_key == "gsk-test-key"
    assert settings.openai_model == "llama-3.3-70b-versatile"
    assert settings.openai_base_url == "https://api.groq.com/openai/v1"


def test_openai_provider_remains_default(monkeypatch) -> None:
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")

    settings = Settings(_env_file=None)

    assert settings.llm_provider == "openai"
    assert settings.openai_api_key == "sk-test-key"
    assert settings.openai_model == "gpt-4o-mini"


def test_backend_env_file_is_absolute_backend_path() -> None:
    assert config_module.BACKEND_ENV_FILE == config_module.BACKEND_DIR / ".env"
    assert config_module.BACKEND_ENV_FILE.is_absolute()
    assert Settings.model_config["env_file"] == str(config_module.BACKEND_ENV_FILE)


def test_load_reads_groq_config_from_env_file(monkeypatch, tmp_path) -> None:
    _clear_settings_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "LLM_PROVIDER=groq",
                "GROQ_API_KEY=fixture-dotenv-key",
                "GROQ_MODEL=qwen/qwen3-32b",
                "GROQ_BASE_URL=https://api.groq.com/openai/v1",
                "ENABLE_LLM=true",
                "BACKEND_CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(config_module, "BACKEND_ENV_FILE", env_file)

    settings = Settings.load()

    assert settings.llm_provider == "groq"
    assert settings.groq_api_key == "fixture-dotenv-key"
    assert settings.openai_api_key == "fixture-dotenv-key"
    assert settings.openai_model == "qwen/qwen3-32b"
    assert settings.openai_base_url == "https://api.groq.com/openai/v1"
    assert settings.enable_llm is True
    assert settings.backend_cors_origins == [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
    ]


def test_groq_qwen3_is_selected_by_default_and_by_env(monkeypatch) -> None:
    _clear_settings_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "fixture-groq-key")

    settings = Settings(_env_file=None)
    assert settings.openai_model == "qwen/qwen3-32b"
    assert settings.openai_base_url == "https://api.groq.com/openai/v1"

    monkeypatch.setenv("GROQ_MODEL", "qwen/qwen3-32b")
    settings = Settings(_env_file=None)
    assert settings.openai_model == "qwen/qwen3-32b"


def test_cors_origins_accept_comma_separated_env(monkeypatch) -> None:
    _clear_settings_env(monkeypatch)
    monkeypatch.setenv(
        "BACKEND_CORS_ORIGINS",
        "http://localhost:5173, http://127.0.0.1:5173 ,http://localhost:5173",
    )

    settings = Settings(_env_file=None)

    assert settings.backend_cors_origins == [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
    ]
    assert "*" not in settings.backend_cors_origins


def test_cors_origins_accept_json_list_env(monkeypatch) -> None:
    _clear_settings_env(monkeypatch)
    monkeypatch.setenv(
        "BACKEND_CORS_ORIGINS",
        '["http://localhost:5173", "https://example.test"]',
    )

    settings = Settings(_env_file=None)

    assert settings.backend_cors_origins == [
        "http://localhost:5173",
        "https://example.test",
        "http://localhost:5174",
    ]
    assert "*" not in settings.backend_cors_origins

