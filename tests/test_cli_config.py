"""Tests for the user config store and CLI commands."""

import os

from geoagent import cli, config_store


def _isolated_config(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setenv("GEOAGENT_CONFIG_PATH", str(path))
    return path


def test_defaults_and_roundtrip(tmp_path, monkeypatch):
    path = _isolated_config(tmp_path, monkeypatch)

    cfg = config_store.load()
    assert cfg["api_port"] == 8001
    assert cfg["groq_keys"] == []

    cfg["groq_keys"] = ["gsk-first", "gsk-second"]
    cfg["gemini_key"] = "gemini-secret"
    cfg["primary_model"] = "openai/gpt-oss-120b"
    config_store.save(cfg, path)

    loaded = config_store.load()
    assert loaded["groq_keys"] == ["gsk-first", "gsk-second"]
    assert loaded["gemini_key"] == "gemini-secret"
    assert loaded["primary_model"] == "openai/gpt-oss-120b"


def test_mask_never_shows_full_secret():
    assert config_store.mask("") == "(not set)"
    assert "secret" not in config_store.mask("gsk-1234567890secret")


def test_apply_to_env_respects_existing_environment(tmp_path, monkeypatch):
    _isolated_config(tmp_path, monkeypatch)
    cfg = config_store.load()
    cfg["groq_keys"] = ["gsk-aaaaaaaaaaaa"]
    cfg["gemini_key"] = "gemini-bbbbbbbbbbbb"
    cfg["primary_model"] = "custom-model"

    for name in ("GROQ_API_KEY_1", "GROQ_API_KEY_2", "GROQ_API_KEY_3",
                 "GROQ_API_KEY_4", "GROQ_API_KEY", "GEMINI_API_KEY",
                 "FALLBACK_MODEL", "GEMINI_MODEL", "GEOAGENT_API_PORT",
                 "GEOAGENT_UI_PORT", "ALLOWED_ORIGINS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PRIMARY_MODEL", "env-wins")
    config_store.apply_to_env(cfg)

    assert os.environ["PRIMARY_MODEL"] == "env-wins"
    assert os.environ["GROQ_API_KEY_1"] == "gsk-aaaaaaaaaaaa"
    assert os.environ["GEMINI_API_KEY"] == "gemini-bbbbbbbbbbbb"


def test_cli_config_set_and_show(tmp_path, monkeypatch, capsys):
    _isolated_config(tmp_path, monkeypatch)

    assert cli.main(["config", "set", "ui_port", "8555"]) == 0
    assert config_store.load()["ui_port"] == 8555

    assert cli.main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "UI port       : 8555" in out
    assert "Gemini key    : (not set)" in out


def test_cli_version(capsys):
    assert cli.main(["version"]) == 0
    assert capsys.readouterr().out.strip()
