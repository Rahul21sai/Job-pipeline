import pytest

from jobfinder import config, llm


class TestExtractJson:
    """Call 1 must survive whatever wrapping the model puts around its JSON."""

    def test_bare_json(self):
        assert llm.extract_json('{"a": 1}') == {"a": 1}

    def test_fenced_json(self):
        raw = '```json\n{"keywords": ["Java"], "subject": "x"}\n```'
        assert llm.extract_json(raw)["keywords"] == ["Java"]

    def test_unlabelled_fence(self):
        assert llm.extract_json('```\n{"a": 2}\n```') == {"a": 2}

    def test_prose_wrapped(self):
        raw = 'Sure! Here is the JSON:\n{"a": 3}\nLet me know if you need more.'
        assert llm.extract_json(raw) == {"a": 3}

    def test_nested_braces_survive_the_slice(self):
        raw = 'text {"a": {"b": [1, 2]}, "c": "}"} trailing'
        assert llm.extract_json(raw)["a"]["b"] == [1, 2]

    def test_unparseable_raises_with_the_payload(self):
        with pytest.raises(llm.LLMError) as excinfo:
            llm.extract_json("I cannot help with that.")
        assert "I cannot help" in str(excinfo.value)


class TestStripCodeFences:
    """Call 2 must return bare LaTeX; models wrap it anyway."""

    def test_latex_fence(self):
        raw = "```latex\n\\documentclass{article}\n\\end{document}\n```"
        out = llm.strip_code_fences(raw)
        assert out.startswith("\\documentclass")
        assert "```" not in out

    def test_tex_fence_uppercase(self):
        out = llm.strip_code_fences("```TEX\n\\documentclass{a}\n```")
        assert out.startswith("\\documentclass")

    def test_bare_fence(self):
        assert llm.strip_code_fences("```\n\\documentclass{a}\n```") == \
               "\\documentclass{a}"

    def test_unfenced_passes_through(self):
        assert llm.strip_code_fences("\\documentclass{a}") == "\\documentclass{a}"

    def test_leading_prose_is_cut(self):
        raw = "Here is your tailored resume:\n\n\\documentclass{article}\nbody"
        out = llm.strip_code_fences(raw)
        assert out.startswith("\\documentclass")
        assert "Here is your" not in out

    def test_a_leading_percent_comment_is_latex_not_prose(self, master_tex):
        """The master opens with "%!TEX program = pdflatex". Cutting straight to
        \\documentclass would silently delete it."""
        assert llm.strip_code_fences(master_tex.strip()) == master_tex.strip()
        assert llm.strip_code_fences(master_tex.strip()).startswith("%!TEX")


class TestTrimText:
    def test_collapses_blank_runs(self):
        assert llm.trim_text("a\n\n\n\n\nb") == "a\n\nb"

    def test_collapses_horizontal_space(self):
        assert llm.trim_text("a     \t  b") == "a b"

    def test_normalises_crlf(self):
        assert llm.trim_text("a\r\nb") == "a\nb"

    def test_actually_saves_tokens_on_a_real_resume(self, master_tex):
        before = llm.estimate_tokens(master_tex)
        after = llm.estimate_tokens(llm.trim_text(master_tex))
        assert after <= before


class TestProviderResolution:
    def test_anthropic_is_on_a_current_model(self):
        _, spec = llm.resolve_provider("anthropic")
        assert spec["model"] == "claude-sonnet-5"

    def test_resolve_none_follows_the_configured_default(self):
        """DEFAULT_PROVIDER comes from JF_PROVIDER in .env, so this asserts the
        wiring rather than a fixed value."""
        name, _ = llm.resolve_provider(None)
        assert name == config.DEFAULT_PROVIDER
        assert name in config.PROVIDERS

    def test_groq_is_available_as_a_fallback(self):
        name, spec = llm.resolve_provider("groq")
        assert name == "groq"
        assert spec["format"] == "openai"

    def test_unknown_provider_lists_the_valid_ones(self):
        with pytest.raises(llm.LLMError) as excinfo:
            llm.resolve_provider("gemini")
        assert "anthropic" in str(excinfo.value)

    def test_missing_key_is_reported_not_raised(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        ok, message = llm.check_key("anthropic")
        assert not ok
        assert "ANTHROPIC_API_KEY" in message

    def test_wrong_provider_key_is_detected(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "gsk_thisisagroqkey")
        ok, message = llm.check_key("anthropic")
        assert not ok
        assert "sk-ant" in message

    def test_plausible_key_passes(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-xxx")
        ok, _ = llm.check_key("anthropic")
        assert ok

    def test_call_without_a_key_fails_before_spending_anything(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        with pytest.raises(llm.LLMError):
            llm.call_llm("sys", "user", provider="anthropic")


class TestAuthErrorDetection:
    """The ICA gateway reports credential problems with three different status
    codes, so detection matches on the body text instead."""

    @pytest.mark.parametrize("body", [
        '{"error":"Invalid icaKey"}',
        '{"error":"Unknown icaKey"}',
        '{"error":"Developer API key has expired"}',
        '{"detail":"Unauthorized"}',
    ])
    def test_credential_errors_are_recognised(self, body):
        assert llm.looks_like_auth_error(body)

    @pytest.mark.parametrize("body", [
        '{"error":"model not found"}',
        '{"error":"bad request body"}',
        "",
    ])
    def test_other_errors_are_not_mistaken_for_auth(self, body):
        assert not llm.looks_like_auth_error(body)
