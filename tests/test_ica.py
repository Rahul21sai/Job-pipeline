"""The ICA gateway adapter.

The gateway's wire format is not publicly documented, so the adapter is
deliberately tolerant about the response shape and configurable about the
request. These tests pin that tolerance: whichever of the plausible shapes the
gateway turns out to use, extraction must find the text rather than fail
opaquely.
"""
import json

import pytest

from jobfinder import config, llm


@pytest.fixture(autouse=True)
def gateway_url(monkeypatch):
    monkeypatch.setitem(config.PROVIDERS["ica"], "base_url",
                        "https://gateway.example.test/ica/v1")


class TestNamespaceSplitting:
    """The OAS spec's server root is .../ica/v1 with the namespace as the first
    path segment. Both forms must work, because the two get conflated."""

    ROOT = "https://gateway.example.test/ica/v1"

    def test_documented_root_has_no_namespace(self):
        assert llm.split_namespace(self.ROOT) == (self.ROOT, None)

    @pytest.mark.parametrize("namespace", ["chat-models", "assistants",
                                           "agents", "digital-workforce"])
    def test_every_documented_namespace_is_recognised(self, namespace):
        assert llm.split_namespace(f"{self.ROOT}/{namespace}") == \
               (self.ROOT, namespace)

    def test_trailing_slash_tolerated(self):
        assert llm.split_namespace(self.ROOT + "/chat-models/") == \
               (self.ROOT, "chat-models")

    def test_unknown_trailing_segment_is_not_treated_as_a_namespace(self):
        assert llm.split_namespace(self.ROOT + "/files") == \
               (self.ROOT + "/files", None)


class TestUrlConstruction:
    ROOT = "https://gateway.example.test/ica/v1"
    EXPECTED = ("https://gateway.example.test/ica/v1/chat-models"
                "/chat/completions")

    def test_documented_route_from_the_root(self):
        assert llm.ica_url(self.ROOT, "/chat/completions", "claude-sonnet-5",
                           namespace="chat-models") == self.EXPECTED

    def test_namespace_already_in_the_base_is_not_duplicated(self):
        """A .env carrying .../ica/v1/chat-models must not yield
        .../chat-models/chat-models/chat/completions."""
        assert llm.ica_url(self.ROOT + "/chat-models", "/chat/completions",
                           "m") == self.EXPECTED

    def test_explicit_namespace_overrides_the_url(self):
        assert llm.ica_url(self.ROOT + "/chat-models", "/chat/completions", "m",
                           namespace="assistants").endswith(
                               "/assistants/chat/completions")

    def test_model_is_substituted(self):
        assert llm.ica_url(self.ROOT, "/{model}/invoke", "claude-sonnet-5",
                           namespace="chat-models").endswith(
                               "/chat-models/claude-sonnet-5/invoke")

    def test_list_url_is_the_namespace_root(self):
        assert llm.ica_list_url(self.ROOT, "chat-models") == \
               self.ROOT + "/chat-models"


class TestAuthHeaders:
    def test_bearer_by_default(self):
        headers = llm.ica_headers("KEY", "Authorization", "Bearer ")
        assert headers["Authorization"] == "Bearer KEY"

    def test_stripped_trailing_space_is_restored(self):
        """dotenv strips trailing whitespace from unquoted values, so
        ICA_AUTH_PREFIX=Bearer arrives as "Bearer" and would send
        "BearerKEY" — rejected with the same opaque error as a bad key."""
        assert llm.ica_headers("KEY", "Authorization", "Bearer")[
            "Authorization"] == "Bearer KEY"

    def test_bare_key(self):
        assert llm.ica_headers("KEY", "X-API-KEY", "")["X-API-KEY"] == "KEY"

    def test_custom_header_name(self):
        headers = llm.ica_headers("KEY", "Integration-Id", "")
        assert "Integration-Id" in headers
        assert "Authorization" not in headers


class TestRequestBodies:
    def body(self, style):
        return llm.ica_body(style, "claude-sonnet-5", "SYS", "USER", 4096)

    def test_openai_style(self):
        body = self.body("openai")
        assert body["model"] == "claude-sonnet-5"
        assert body["messages"][0] == {"role": "system", "content": "SYS"}
        assert body["messages"][1] == {"role": "user", "content": "USER"}

    def test_anthropic_style(self):
        body = self.body("anthropic")
        assert body["system"] == "SYS"
        assert body["messages"] == [{"role": "user", "content": "USER"}]

    def test_prompt_style(self):
        body = self.body("prompt")
        assert body["model_id_or_name"] == "claude-sonnet-5"
        assert body["prompt"] == "USER"
        assert body["parameters"]["max_new_tokens"] == 4096

    def test_unknown_style_falls_back_to_openai(self):
        assert "messages" in self.body("something-else")

    def test_all_bodies_are_json_serialisable(self):
        for style in config.ICA_STYLE_CANDIDATES:
            json.dumps(self.body(style))

    # ── reasoning control ────────────────────────────────────────────────────
    # The gateway's Claude models default to extended thinking, which can eat
    # the whole token budget and return empty content. ica_body injects a
    # reasoning control from config.ICA_REASONING_EFFORT so that cannot happen
    # silently. See the config comment and TestResponseExtraction below.
    def test_openai_body_carries_the_configured_reasoning_effort(self):
        assert self.body("openai")["reasoning_effort"] == "minimal"

    def test_anthropic_body_disables_thinking_at_minimal(self):
        # The anthropic wire format has no reasoning_effort field, so minimal
        # is expressed as thinking disabled.
        assert self.body("anthropic")["thinking"] == {"type": "disabled"}

    def test_a_higher_effort_passes_through_and_keeps_thinking(self, monkeypatch):
        monkeypatch.setattr(config, "ICA_REASONING_EFFORT", "high")
        assert self.body("openai")["reasoning_effort"] == "high"
        # At a real effort level the anthropic body must NOT disable thinking.
        assert "thinking" not in self.body("anthropic")

    def test_an_empty_effort_omits_the_openai_field(self, monkeypatch):
        monkeypatch.setattr(config, "ICA_REASONING_EFFORT", "")
        assert "reasoning_effort" not in self.body("openai")
        # Empty still means "do not think" on the anthropic format.
        assert self.body("anthropic")["thinking"] == {"type": "disabled"}

    def test_bodies_stay_json_serialisable_with_reasoning_control(self):
        for style in config.ICA_STYLE_CANDIDATES:
            json.dumps(self.body(style))


class TestResponseExtraction:
    """One of these is the real ICA shape. All must work."""

    @pytest.mark.parametrize("payload,expected", [
        ({"choices": [{"message": {"content": "hello"}}]}, "hello"),
        ({"choices": [{"text": "hello"}]}, "hello"),
        ({"content": [{"type": "text", "text": "hello"}]}, "hello"),
        ({"response": "hello"}, "hello"),
        ({"result": "hello"}, "hello"),
        ({"output": "hello"}, "hello"),
        ({"output_text": "hello"}, "hello"),
        ({"generated_text": "hello"}, "hello"),
        ({"completion": "hello"}, "hello"),
        ({"text": "hello"}, "hello"),
        ({"message": {"content": "hello"}}, "hello"),
        ({"data": {"response": "hello"}}, "hello"),
        ({"data": {"text": "hello"}}, "hello"),
        ({"results": [{"generated_text": "hello"}]}, "hello"),
        ("hello", "hello"),
    ])
    def test_known_shapes(self, payload, expected):
        assert llm.extract_ica_text(payload) == expected

    def test_multi_block_content_is_joined(self):
        payload = {"content": [{"text": "one "}, {"text": "two"}]}
        assert llm.extract_ica_text(payload) == "one two"

    def test_a_split_latex_document_is_reassembled(self, master_tex):
        """The bug this guards against: taking only content[0] truncates a
        multi-block response. For Call 2 that means half a LaTeX document,
        which then fails the structure guard for entirely the wrong reason."""
        midpoint = len(master_tex) // 2
        payload = {"content": [{"type": "text", "text": master_tex[:midpoint]},
                               {"type": "text", "text": master_tex[midpoint:]}]}
        assert llm.extract_ica_text(payload) == master_tex.strip()

    def test_blocks_of_bare_strings(self):
        assert llm.extract_ica_text({"content": ["a", "b"]}) == "ab"

    @pytest.mark.parametrize("key", ["content", "output", "results",
                                     "generations", "outputs"])
    def test_block_lists_under_any_plausible_key(self, key):
        assert llm.extract_ica_text({key: [{"text": "one "},
                                           {"text": "two"}]}) == "one two"

    def test_block_lists_win_over_scalar_paths(self):
        """A single-block scalar path must not shadow a longer block list."""
        payload = {"content": [{"text": "full "}, {"text": "answer"}],
                   "response": "truncated"}
        assert llm.extract_ica_text(payload) == "full answer"

    def test_latex_survives_extraction_unmangled(self):
        """Call 2 comes back through this path — backslashes must survive."""
        tex = "\\documentclass{article}\n\\begin{document}$x$\\end{document}"
        assert llm.extract_ica_text({"response": tex}) == tex

    def test_empty_string_is_not_accepted_as_the_answer(self):
        with pytest.raises(llm.LLMError):
            llm.extract_ica_text({"response": "   "})

    def test_unknown_shape_reports_the_payload(self):
        with pytest.raises(llm.LLMError) as excinfo:
            llm.extract_ica_text({"unexpected": {"nested": "value"}})
        message = str(excinfo.value)
        assert "unexpected" in message
        assert "ICA_TEXT_PATHS" in message, "should say how to fix it"

    # ── the thinking-exhausted shape ─────────────────────────────────────────
    # Observed live 2026-10-08: claude-sonnet-5 at max_tokens=8192 spent the
    # whole budget reasoning and returned finish_reason "length" with empty
    # content and a populated thinking block. The old parser called this an
    # unknown shape and told the reader to edit ICA_TEXT_PATHS — the wrong file.
    EXHAUSTED = {
        "choices": [{
            "finish_reason": "length",
            "message": {"content": "", "role": "assistant",
                        "reasoning_content": "",
                        "thinking_blocks": [{"type": "thinking",
                                             "thinking": "",
                                             "signature": "abc"}]},
        }],
    }

    def test_exhausted_thinking_is_named_not_blamed_on_the_paths(self):
        with pytest.raises(llm.LLMError) as excinfo:
            llm.extract_ica_text(self.EXHAUSTED)
        message = str(excinfo.value).lower()
        assert "reasoning" in message and "budget" in message
        assert "ica_reasoning_effort" in message, "should name the real knob"
        assert "ica_text_paths" not in message, "must not send them to the parser"

    def test_the_same_diagnosis_for_reasoning_content_without_blocks(self):
        payload = {"choices": [{"finish_reason": "length",
                                "message": {"content": "",
                                            "reasoning_content": "thinking..."}}]}
        with pytest.raises(llm.LLMError) as excinfo:
            llm.extract_ica_text(payload)
        assert "reasoning" in str(excinfo.value).lower()

    def test_a_length_finish_with_real_content_is_still_returned(self):
        """A genuine truncation of a real answer must NOT be swallowed by the
        new diagnostic — the content is there, just cut short, and Call 2's
        own retry loop is what grows the budget for it."""
        payload = {"choices": [{"finish_reason": "length",
                                "message": {"content": "half a document",
                                            "thinking_blocks": [{"thinking": "x"}]}}]}
        assert llm.extract_ica_text(payload) == "half a document"

    def test_empty_content_without_thinking_stays_the_generic_error(self):
        """No thinking block means it is not the reasoning-exhaustion case, so
        the generic 'unknown shape' guidance is still the right one."""
        payload = {"choices": [{"finish_reason": "stop",
                                "message": {"content": ""}}]}
        with pytest.raises(llm.LLMError) as excinfo:
            llm.extract_ica_text(payload)
        assert "ICA_TEXT_PATHS" in str(excinfo.value)


class TestProviderRegistration:
    def test_ica_is_selectable(self):
        name, spec = llm.resolve_provider("ica")
        assert name == "ica"
        assert spec["format"] == "ica"
        assert spec["base_url"] == "https://gateway.example.test/ica/v1"

    def test_a_gateway_url_is_required(self, monkeypatch):
        monkeypatch.setitem(config.PROVIDERS["ica"], "base_url", "")
        monkeypatch.setenv("ICA_API_KEY", "fixture-only")
        ok, message = llm.check_key("ica")
        assert not ok and "ICA_BASE_URL" in message

    def test_no_key_prefix_validation(self, monkeypatch):
        """The ICA key format is unknown, so it must not be rejected."""
        monkeypatch.setenv("ICA_API_KEY", "whatever-shape-this-is")
        ok, _ = llm.check_key("ica")
        assert ok

    def test_missing_key_is_reported(self, monkeypatch):
        monkeypatch.delenv("ICA_API_KEY", raising=False)
        ok, message = llm.check_key("ica")
        assert not ok
        assert "ICA_API_KEY" in message

    def test_unprobed_gateway_is_flagged(self, monkeypatch):
        monkeypatch.setenv("ICA_API_KEY", "k")
        monkeypatch.setattr(config, "ICA_INVOKE_PATH", "")
        ok, message = llm.check_key("ica")
        assert ok, "an unprobed gateway is a warning, not a hard failure"
        assert "ica-probe" in message


class TestCallIca:
    @pytest.fixture
    def stub_post(self, monkeypatch):
        """Capture the outgoing request and control the response."""
        import requests

        captured: dict = {}
        state = {"status": 200,
                 "payload": {"choices": [{"message": {"content": "hi"}}],
                             "usage": {"prompt_tokens": 12,
                                       "completion_tokens": 3}}}

        class FakeResponse:
            status_code = property(lambda self: state["status"])

            @property
            def text(self):
                payload = state["payload"]
                # A real plain-text response exposes the raw body, not JSON.
                return payload if isinstance(payload, str) \
                    else json.dumps(payload)

            def json(self):
                if isinstance(state["payload"], str):
                    raise ValueError("not json")
                return state["payload"]

        def fake_post(url, headers=None, json=None, timeout=None):
            captured.update(url=url, headers=headers, body=json, timeout=timeout)
            return FakeResponse()

        monkeypatch.setattr(requests, "post", fake_post)
        monkeypatch.setenv("ICA_API_KEY", "test-key")
        return {"captured": captured, "state": state}

    def call(self):
        _, spec = llm.resolve_provider("ica")
        return llm._call_ica(spec, "SYS", "USER", 512)

    def test_returns_text_and_usage(self, stub_post):
        text, usage = self.call()
        assert text == "hi"
        assert usage.input_tokens == 12
        assert usage.output_tokens == 3

    def test_uses_the_configured_url_and_auth(self, stub_post, monkeypatch):
        monkeypatch.setattr(config, "ICA_INVOKE_PATH", "/{model}/invoke")
        monkeypatch.setattr(config, "ICA_AUTH_HEADER", "X-API-KEY")
        monkeypatch.setattr(config, "ICA_AUTH_PREFIX", "")
        self.call()
        captured = stub_post["captured"]
        assert captured["url"].endswith("/claude-sonnet-5/invoke")
        assert captured["headers"]["X-API-KEY"] == "test-key"

    def test_anthropic_usage_field_names(self, stub_post):
        stub_post["state"]["payload"] = {
            "content": [{"text": "hi"}],
            "usage": {"input_tokens": 7, "output_tokens": 2}}
        _, usage = self.call()
        assert usage.input_tokens == 7

    def test_missing_usage_is_zero_not_an_error(self, stub_post):
        stub_post["state"]["payload"] = {"response": "hi"}
        _, usage = self.call()
        assert usage.input_tokens == 0

    @pytest.mark.parametrize("status,body,hint", [
        (404, {"error": "not found"}, "ica-probe"),
        (401, {"error": "Developer API key has expired"}, "regenerate"),
        (401, {"error": "Unknown icaKey"}, "regenerate"),
        (400, {"error": "Invalid icaKey"}, "regenerate"),
    ])
    def test_failures_carry_an_actionable_hint(self, stub_post, status, body,
                                               hint):
        stub_post["state"]["status"] = status
        stub_post["state"]["payload"] = body
        with pytest.raises(llm.LLMError) as excinfo:
            self.call()
        message = str(excinfo.value)
        assert hint in message or "ica-probe" in message

    def test_expired_key_is_reported_as_a_credential_problem(self, stub_post):
        """This is the real failure seen after a month: the wiring is intact and
        the key simply aged out. The message must say so."""
        stub_post["state"]["status"] = 401
        stub_post["state"]["payload"] = {
            "error": "Developer API key has expired"}
        with pytest.raises(llm.LLMError) as excinfo:
            self.call()
        assert "rejected the credential" in str(excinfo.value)

    def test_plain_text_response_is_accepted(self, stub_post):
        stub_post["state"]["payload"] = "just the text"
        text, _ = self.call()
        assert text == "just the text"
