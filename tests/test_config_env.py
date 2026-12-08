""".env must beat the OS environment, and doctor must explain gateway errors.

Found on the real machine, not by reading code: an ICA_API_KEY at Windows User
scope silently beat the fresh key written into .env, because python-dotenv's
default never overrides an existing variable. Every call authenticated with a
key nobody had just pasted, which looks exactly like "my new key doesn't work".

These tests build their own .env in tmp_path. None of them read the real one.
"""
from __future__ import annotations

import os

import jf
from jobfinder import config


def _write_env(tmp_path, text):
    (tmp_path / ".env").write_text(text, encoding="utf-8")


class TestDotenvWins:
    def test_dotenv_overrides_a_different_os_value(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "ROOT", tmp_path)
        monkeypatch.setattr(config, "ENV_OVERRIDDEN", [])
        monkeypatch.setenv("JF_TEST_KEY", "stale-os-value")
        _write_env(tmp_path, "JF_TEST_KEY=fresh-dotenv-value\n")

        config._load_dotenv()

        assert os.environ["JF_TEST_KEY"] == "fresh-dotenv-value"

    def test_the_override_is_recorded_by_name_only(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "ROOT", tmp_path)
        monkeypatch.setattr(config, "ENV_OVERRIDDEN", [])
        monkeypatch.setenv("JF_TEST_KEY", "stale-os-value")
        _write_env(tmp_path, "JF_TEST_KEY=fresh-dotenv-value\n")

        config._load_dotenv()

        assert config.ENV_OVERRIDDEN == ["JF_TEST_KEY"]
        # Names only. A credential value must never land in a list that doctor
        # prints to a terminal.
        assert not any("value" in item for item in config.ENV_OVERRIDDEN)

    def test_an_identical_os_value_is_not_reported(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "ROOT", tmp_path)
        monkeypatch.setattr(config, "ENV_OVERRIDDEN", [])
        monkeypatch.setenv("JF_TEST_KEY", "same")
        _write_env(tmp_path, "JF_TEST_KEY=same\n")

        config._load_dotenv()

        assert config.ENV_OVERRIDDEN == []

    def test_an_empty_dotenv_value_does_not_count_as_a_conflict(self, tmp_path,
                                                                monkeypatch):
        """.env.example ships blank placeholders. A blank line is not a decision
        to override anything."""
        monkeypatch.setattr(config, "ROOT", tmp_path)
        monkeypatch.setattr(config, "ENV_OVERRIDDEN", [])
        monkeypatch.setenv("JF_TEST_KEY", "set-in-os")
        _write_env(tmp_path, "JF_TEST_KEY=\n")

        config._load_dotenv()

        assert config.ENV_OVERRIDDEN == []

    def test_no_dotenv_file_is_a_no_op(self, tmp_path, monkeypatch):
        monkeypatch.setattr(config, "ROOT", tmp_path)
        monkeypatch.setattr(config, "ENV_OVERRIDDEN", [])
        monkeypatch.setenv("JF_TEST_KEY", "untouched")

        config._load_dotenv()

        assert os.environ["JF_TEST_KEY"] == "untouched"
        assert config.ENV_OVERRIDDEN == []


class TestGatewayErrorsAreExplained:
    """Three errors, three different problems. "Unknown" in particular reads
    like "expired" and is not."""

    def test_unknown_is_not_called_expired(self):
        text = jf._explain_gateway_error('401 {"error":"Unknown icaKey"}')
        assert "no record" in text
        assert "not expired" in text

    def test_expired_says_regenerate(self):
        text = jf._explain_gateway_error(
            '401 {"error":"Developer API key has expired"}')
        assert "aged out" in text

    def test_invalid_points_at_the_paste(self):
        text = jf._explain_gateway_error('400 {"error":"Invalid icaKey"}')
        assert "malformed" in text

    def test_anything_else_adds_nothing(self):
        assert jf._explain_gateway_error("503 upstream timeout") == ""
