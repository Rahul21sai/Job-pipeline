"""Provider-agnostic LLM access.

The provider table is ported from resume_studio.html, where the model choices
were shaken out against real free-tier rate limits. Anthropic is the default
for quality; Groq exists so a 20-company batch sweep does not cost money; ICA
reaches Claude through IBM's gateway.
"""
from __future__ import annotations

import json
import math
import random
import os
import re
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

from . import config


class LLMError(RuntimeError):
    pass


class GatewayThrottled(LLMError):
    def __init__(self, provider: str, waited: float = 0, retry_after: float = 0):
        super().__init__(f"{provider} gateway is throttling requests. "
                         f"Waited {waited:g} seconds in retry delays.")
        self.retry_after = retry_after


class CredentialRejected(LLMError):
    pass


class _TransientFailure(LLMError):
    pass


def _retry_after_seconds(header: str) -> float:
    """Retry-After can be seconds or an HTTP date."""
    if not header:
        return 0
    try:
        delay = float(header)
    except ValueError:
        try:
            delay = parsedate_to_datetime(header).timestamp() - time.time()
        except (ValueError, TypeError, OverflowError, OSError):
            return 0
    return max(0, delay) if math.isfinite(delay) else 0


def _check_http_error(provider: str, response) -> None:
    """Classify only error responses. Never echo an upstream request/body."""
    status = response.status_code
    if status == 200:
        return
    body = response.text.lower()
    reason = next((marker for marker in ("unknown icakey", "invalid icakey",
                                         "developer api key has expired")
                   if marker in body), "")
    denied = re.search(r"\b(?:invalid|expired|unknown) (?:api[ _-]?key|token|credential)"
                       r"|\b(?:authentication failed|unauthorized|not authorized)\b", body)
    if status in (401, 403) or reason or (status == 400 and denied):
        detail = f" ({reason})" if reason else ""
        raise CredentialRejected(f"{provider} rejected the credential or denied "
                                 f"access (HTTP {status}){detail}. Check the key "
                                 "and permissions, or regenerate an expired key.")
    if status == 429 or (status >= 400 and re.search(
            r"rate[ _-]?limit(?:ed|error|ing|_error)?\b|too many requests", body)):
        headers = getattr(response, "headers", {})
        raise GatewayThrottled(provider, retry_after=_retry_after_seconds(
            headers.get("Retry-After", "")))
    if 500 <= status <= 599:
        raise _TransientFailure(f"{provider} returned HTTP {status}.")
    hint = " Run `jf ica-probe` to check the invoke path." if provider == "ica" else ""
    raise LLMError(f"{provider} returned HTTP {status}.{hint}")


@dataclass
class Usage:
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0


# ── Token thrift ─────────────────────────────────────────────────────────────
def trim_text(text: str) -> str:
    """Collapse whitespace before sending. On a resume + JD payload this saves
    a few hundred tokens, which matters on Groq's 30K TPM free tier."""
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def estimate_tokens(text: str) -> int:
    """Rough 1 token per 4 characters, same heuristic as resume_studio."""
    return max(1, len(text) // 4)


# ── JSON extraction ──────────────────────────────────────────────────────────
def extract_json(raw: str) -> dict:
    """Three strategies, in order of trust. Ported from resume_studio, where
    this is what made Call 1 reliable."""
    try:
        return json.loads(raw)
    except Exception:
        pass

    stripped = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.IGNORECASE)
    stripped = re.sub(r"\s*```$", "", stripped).strip()
    try:
        return json.loads(stripped)
    except Exception:
        pass

    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(raw[start : end + 1])
        except Exception:
            pass

    raise LLMError(
        "Could not parse JSON from the model response.\n"
        f"First 500 chars:\n{raw[:500]}"
    )


def strip_code_fences(raw: str) -> str:
    """Call 2 must return bare LaTeX. Models sometimes wrap it anyway."""
    out = raw.strip()
    out = re.sub(r"^```(?:latex|tex)?\s*\n?", "", out, flags=re.IGNORECASE)
    out = re.sub(r"\n?\s*```$", "", out).strip()

    # Some models prepend a sentence before the source. Drop leading lines
    # until the first that looks like LaTeX.
    #
    # A leading "%" line is LaTeX, not prose: the master resume opens with
    # "%!TEX program = pdflatex", and cutting straight to \documentclass would
    # silently delete it.
    lines = out.split("\n")
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(("%", "\\")):
            return "\n".join(lines[index:]).strip()
        # Prose line: keep scanning.
    return out.strip()


# ── Provider dispatch ────────────────────────────────────────────────────────
def resolve_provider(name: str | None = None) -> tuple[str, dict]:
    key = (name or config.DEFAULT_PROVIDER).lower()
    if key not in config.PROVIDERS:
        raise LLMError(
            f"Unknown provider {key!r}. Available: "
            f"{', '.join(config.PROVIDERS)}"
        )
    return key, config.PROVIDERS[key]


def api_key_for(provider: str) -> str:
    _, spec = resolve_provider(provider)
    return os.environ.get(spec["api_key_env"], "")


def check_key(provider: str) -> tuple[bool, str]:
    """(ok, message) — used by `jf doctor` and before spending a call."""
    name, spec = resolve_provider(provider)
    key = api_key_for(name)
    if not key:
        return False, (f"{spec['api_key_env']} is not set. Get a key at "
                       f"{spec['hint']} and put it in .env")
    if spec.get("key_prefix") and not key.startswith(spec["key_prefix"]):
        return False, (f"{spec['api_key_env']} does not start with "
                       f"{spec['key_prefix']!r} — wrong provider's key?")
    if name == "ica" and not spec["base_url"].startswith("https://"):
        return False, "Set ICA_BASE_URL to the HTTPS URL issued by your gateway administrator."
    if name == "ica" and not config.ICA_INVOKE_PATH:
        return True, (f"{spec['api_key_env']} present ({spec['model']}), but "
                      f"ICA_INVOKE_PATH is unset — run `jf ica-probe`")
    return True, f"{spec['api_key_env']} present ({spec['model']})"


last_usage: Usage | None = None


def call_llm(
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = config.DEFAULT_MAX_TOKENS,
    provider: str | None = None,
    retries: int | None = None,
    model: str | None = None,
) -> str:
    """Send one request and return the response text.

    `model` overrides the provider's default for this call only. It exists so
    one job can use a cheaper model than another on the same provider: the
    eligibility classifier returns a single enum token and runs on
    `claude-haiku-4-5` (ICA cost tier 0x), while tailoring stays on
    `claude-sonnet-5` (1.5x) where quality is visible in the output. The
    override is applied by shallow-copying the provider spec, so none of the
    three transport functions need to know about it.
    """
    global last_usage
    name, spec = resolve_provider(provider)
    ok, message = check_key(name)
    if not ok:
        raise LLMError(message)
    if model:
        spec = {**spec, "model": model}

    # An explicit attempt count (notably retries=1 for doctor/classification)
    # applies even to throttling. Normal tailoring can retry throttling until
    # its sleep budget is spent. Transport failures still get at most 3 tries.
    try:
        budget = float(config.env("JF_LLM_RETRY_WAIT_SECONDS", "300"))
    except ValueError:
        budget = -1
    if not math.isfinite(budget) or budget < 0:
        raise LLMError("JF_LLM_RETRY_WAIT_SECONDS must be finite and non-negative.")
    if retries is not None and retries < 1:
        raise LLMError("retries must allow at least one attempt.")
    waited = 0.0
    attempt = 0
    while True:
        attempt += 1
        try:
            if spec["format"] == "anthropic":
                text, usage = _call_anthropic(spec, system_prompt, user_prompt,
                                              max_tokens)
            elif spec["format"] == "ica":
                text, usage = _call_ica(spec, system_prompt, user_prompt,
                                        max_tokens)
            else:
                text, usage = _call_openai_compatible(
                    spec, system_prompt, user_prompt, max_tokens)
            last_usage = usage
            return text
        except GatewayThrottled as exc:
            remaining = budget - waited
            if (remaining <= 0 or exc.retry_after > remaining or
                    (retries is not None and attempt >= retries)):
                raise GatewayThrottled(name, round(waited, 2), exc.retry_after) from None
            ceiling = min(60.0, 2 ** min(attempt, 6))
            delay = min(remaining, max(exc.retry_after,
                                       random.uniform(ceiling / 2, ceiling)))
        except _TransientFailure as exc:
            delay = min(2 ** min(attempt, 6), budget - waited)
            if attempt >= (retries or 3) or delay <= 0:
                raise LLMError(f"{name} call failed after {attempt} attempts: {exc}") from None
        except LLMError:
            raise
        except Exception as exc:
            # Keep the public API stable without replaying a bad payload or
            # printing a raw SDK error (it can contain request data).
            raise LLMError(f"{name} call failed ({type(exc).__name__}).") from None
        time.sleep(delay)
        waited += delay


def _call_anthropic(spec, system_prompt, user_prompt, max_tokens):
    try:
        import anthropic
    except ImportError as exc:
        raise LLMError("anthropic package not installed — "
                       "run: pip install -r requirements.txt") from exc
    client = anthropic.Anthropic(api_key=os.environ[spec["api_key_env"]],
                                 max_retries=0)
    try:
        message = client.messages.create(
            model=spec["model"], max_tokens=max_tokens, system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}])
    except anthropic.APIStatusError as exc:
        _check_http_error("anthropic", exc.response)
        raise LLMError("Unexpected response from Anthropic.") from None
    except anthropic.APIConnectionError:
        raise _TransientFailure("Could not connect to Anthropic.") from None
    text = "".join(block.text for block in message.content
                   if getattr(block, "type", None) == "text")
    usage = Usage(spec["model"], spec["model"],
                  getattr(message.usage, "input_tokens", 0),
                  getattr(message.usage, "output_tokens", 0))
    return text.strip(), usage


def _post(url, **kwargs):
    import requests

    try:
        return requests.post(url, **kwargs)
    except (requests.ConnectionError, requests.Timeout):
        raise _TransientFailure("Connection to provider failed or timed out.") from None


def _call_openai_compatible(spec, system_prompt, user_prompt, max_tokens):
    response = _post(
        f"{spec['base_url']}/chat/completions",
        headers={
            "Authorization": f"Bearer {os.environ[spec['api_key_env']]}",
            "Content-Type": "application/json",
        },
        json={
            "model": spec["model"],
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=180,
    )
    _check_http_error(spec["model"], response)
    payload = response.json()
    text = payload["choices"][0]["message"]["content"]
    used = payload.get("usage", {})
    usage = Usage(spec["model"], spec["model"],
                  used.get("prompt_tokens", 0),
                  used.get("completion_tokens", 0))
    return text.strip(), usage


# ── ICA gateway ──────────────────────────────────────────────────────────────
# Response shapes to try, in order. The ICA gateway's payload is not publicly
# documented, so extraction is tolerant rather than assumed: whichever of these
# yields a non-empty string wins, and an unrecognised shape reports the raw
# payload instead of failing silently.
ICA_TEXT_PATHS: tuple[tuple, ...] = (
    ("choices", 0, "message", "content"),   # OpenAI-compatible
    ("choices", 0, "text"),
    ("content", 0, "text"),                 # Anthropic-native
    ("response",),
    ("result",),
    ("output",),
    ("output_text",),
    ("generated_text",),
    ("completion",),
    ("text",),
    ("message", "content"),
    ("data", "response"),
    ("data", "text"),
    ("results", 0, "generated_text"),
)

# Keys whose value may be a list of content blocks that must be concatenated.
ICA_BLOCK_KEYS = ("content", "output", "results", "generations", "outputs")


def _dig(payload, path: tuple):
    """Follow a path of dict keys and list indices, or return None."""
    node = payload
    for step in path:
        if isinstance(step, int):
            if not isinstance(node, (list, tuple)) or len(node) <= step:
                return None
            node = node[step]
        else:
            if not isinstance(node, dict) or step not in node:
                return None
            node = node[step]
    return node


def _join_blocks(node) -> str:
    """Concatenate a list of content blocks into one string."""
    if not isinstance(node, list):
        return ""
    parts: list[str] = []
    for block in node:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict):
            for key in ("text", "generated_text", "content", "output_text"):
                value = block.get(key)
                if isinstance(value, str):
                    parts.append(value)
                    break
    return "".join(parts)


def _finished_on_length_while_thinking(payload) -> bool:
    """True when the model hit max_tokens mid-reasoning and emitted no content.

    The signature of that failure is specific: an OpenAI-shaped choice whose
    finish_reason is 'length', whose message.content is empty, and whose message
    carries a non-empty reasoning_content or thinking_blocks. Checked narrowly
    so an ordinary length-truncation of a real answer is NOT swallowed by it.
    """
    if not isinstance(payload, dict):
        return False
    choice = _dig(payload, ("choices", 0))
    if not isinstance(choice, dict) or choice.get("finish_reason") != "length":
        return False
    message = choice.get("message")
    if not isinstance(message, dict):
        return False
    if (message.get("content") or "").strip():
        return False
    reasoning = (message.get("reasoning_content") or "").strip()
    blocks = message.get("thinking_blocks") or []
    return bool(reasoning or blocks)


def extract_ica_text(payload) -> str:
    """Pull the assistant text out of whatever shape ICA returned."""
    if isinstance(payload, str):
        return payload.strip()

    # Block lists are checked before the indexed paths below. Indexing block 0
    # would silently truncate a multi-block response, which for Call 2 means a
    # half-written LaTeX document that then fails the structure guard for the
    # wrong reason.
    for key in ICA_BLOCK_KEYS:
        joined = _join_blocks(_dig(payload, (key,)))
        if joined.strip():
            return joined.strip()

    for path in ICA_TEXT_PATHS:
        node = _dig(payload, path)
        if isinstance(node, str) and node.strip():
            return node.strip()
        joined = _join_blocks(node)
        if joined.strip():
            return joined.strip()

    # Distinguish "parser does not know this shape" from "the model produced no
    # text". A thinking-enabled model that hits max_tokens while reasoning
    # answers with finish_reason "length", an empty content string, and a
    # populated thinking block. That is a token-budget problem, not a missing
    # path, and pointing the reader at ICA_TEXT_PATHS sends them to fix the
    # wrong file (this is exactly what happened on 2026-10-08).
    if _finished_on_length_while_thinking(payload):
        raise LLMError(
            "ICA returned an empty response: the model used its entire "
            "max_tokens budget on reasoning (finish_reason 'length', empty "
            "content, non-empty thinking block) and never emitted an answer. "
            "Lower reasoning or raise the budget: set ICA_REASONING_EFFORT="
            "minimal in .env (the default), or increase max_tokens for this "
            "call."
        )

    raise LLMError(
        "Could not find the response text in the ICA payload. Add the correct "
        "path to ICA_TEXT_PATHS in jobfinder/llm.py.\nPayload keys: "
        f"{list(payload) if isinstance(payload, dict) else type(payload)}\n"
        f"First 600 chars: {str(payload)[:600]}"
    )


def split_namespace(base_url: str) -> tuple[str, str | None]:
    """(root, namespace) for a base URL that may already carry a namespace.

    Accepts both the documented server root (.../ica/v1) and a
    namespace-qualified URL (.../ica/v1/chat-models), so an existing .env does
    not break when the two are conflated.
    """
    trimmed = base_url.rstrip("/")
    for namespace in config.ICA_NAMESPACES:
        if trimmed.endswith("/" + namespace):
            return trimmed[: -(len(namespace) + 1)], namespace
    return trimmed, None


def ica_url(base_url: str, path_template: str, model: str,
            namespace: str | None = None) -> str:
    """Build POST {root}/{namespace}/chat/completions per the OAS spec."""
    root, from_url = split_namespace(base_url)
    resolved = namespace or from_url or config.ICA_NAMESPACE
    path = path_template.replace("{model}", model)
    return f"{root}/{resolved}{path}" if resolved else root + path


def ica_list_url(base_url: str, namespace: str | None = None) -> str:
    """GET {root}/{namespace} — the model/assistant listing endpoint."""
    root, from_url = split_namespace(base_url)
    return f"{root}/{namespace or from_url or config.ICA_NAMESPACE}"


def ica_headers(api_key: str, header: str, prefix: str) -> dict[str, str]:
    """Build the auth headers, tolerating a stripped trailing space.

    The working prefix for this gateway is "Bearer " — with the space. dotenv
    strips trailing whitespace from unquoted values, so ICA_AUTH_PREFIX=Bearer
    arrives as "Bearer" and would produce "Bearer<key>", which the gateway
    rejects with the same opaque "Invalid icaKey" as a genuinely bad key.
    """
    if prefix and not prefix.endswith(" "):
        prefix += " "
    return {header: f"{prefix}{api_key}", "Content-Type": "application/json",
            "Accept": "application/json"}


def ica_body(style: str, model: str, system_prompt: str, user_prompt: str,
             max_tokens: int) -> dict:
    """Build the request body for one of the candidate wire formats.

    Reasoning control is injected per-style from config.ICA_REASONING_EFFORT.
    Without it, a thinking-enabled Claude model behind this gateway can spend
    the whole max_tokens budget reasoning and return empty content — see the
    config comment. "minimal"/"" map to thinking-disabled on the anthropic wire
    format, since that style has no reasoning_effort field.
    """
    effort = config.ICA_REASONING_EFFORT
    if style == "anthropic":
        body = {"model": model, "max_tokens": max_tokens,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}]}
        if effort in ("", "minimal"):
            body["thinking"] = {"type": "disabled"}
        return body
    if style == "prompt":
        # Some IBM gateways take a flat prompt plus a parameters block.
        return {"model_id_or_name": model, "prompt": user_prompt,
                "system_prompt": system_prompt,
                "parameters": {"max_new_tokens": max_tokens}}
    # default: openai-compatible
    body = {"model": model, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system_prompt},
                         {"role": "user", "content": user_prompt}]}
    if effort:
        body["reasoning_effort"] = effort
    return body


def looks_like_auth_error(body: str) -> bool:
    """Whether a non-200 body means 'route fine, credential not'.

    Needed because the ICA gateway answers a bad credential with
    400 {"error":"Invalid icaKey"} rather than a 401.
    """
    lowered = (body or "").lower()
    return any(marker in lowered for marker in config.ICA_AUTH_ERROR_MARKERS)


def _call_ica(spec, system_prompt, user_prompt, max_tokens):
    api_key = os.environ[spec["api_key_env"]]
    model = spec["model"]
    url = ica_url(spec["base_url"], config.ICA_INVOKE_PATH, model)

    body = ica_body(config.ICA_REQUEST_STYLE, model, system_prompt,
                    user_prompt, max_tokens)
    # The credential goes in a header by default, or in the body if the probe
    # found that this gateway wants it there.
    if config.ICA_AUTH_BODY_FIELD:
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json"}
        body = {**body, config.ICA_AUTH_BODY_FIELD: api_key}
    else:
        headers = ica_headers(api_key, config.ICA_AUTH_HEADER,
                              config.ICA_AUTH_PREFIX)

    response = _post(url, headers=headers, json=body, timeout=config.ICA_TIMEOUT)
    _check_http_error("ica", response)
    try:
        payload = response.json()
    except ValueError:
        payload = response.text

    text = extract_ica_text(payload)
    used = payload.get("usage", {}) if isinstance(payload, dict) else {}
    usage = Usage(
        "ica", model,
        used.get("prompt_tokens", used.get("input_tokens", 0)) or 0,
        used.get("completion_tokens", used.get("output_tokens", 0)) or 0,
    )
    return text, usage


def list_ica_models(namespace: str | None = None) -> list[dict]:
    """Available models on the gateway, in the OpenAI models.list shape."""
    import requests

    _, spec = resolve_provider("ica")
    api_key = api_key_for("ica")
    ok, message = check_key("ica")
    if not ok:
        raise LLMError(message)
    url = ica_list_url(spec["base_url"], namespace)
    response = requests.get(
        url, headers={"Authorization": f"Bearer {api_key}",
                      "Accept": "application/json"},
        timeout=config.ICA_LIST_TIMEOUT)
    if response.status_code != 200:
        raise LLMError(f"GET {url} returned HTTP {response.status_code}: "
                       f"{response.text[:300]}")
    payload = response.json()
    items = payload.get("data", payload) if isinstance(payload, dict) else payload
    return items if isinstance(items, list) else []


def probe_ica(verbose: bool = True) -> dict | None:
    """Discover the ICA gateway's wire format empirically.

    Staged so it costs a couple of dozen small requests rather than the full
    cross product. A 404 rules out an invoke path whatever the credential; an
    auth-shaped error means the route is right and the credential placement is
    not.

    Returns the working combination, or None.
    """
    import requests

    _, spec = resolve_provider("ica")
    api_key = api_key_for("ica")
    ok, message = check_key("ica")
    if not ok:
        raise LLMError(message)
    model, base = spec["model"], spec["base_url"]

    def attempt(path, header, prefix, style, body_field=None, max_tokens=16):
        url = ica_url(base, path, model)
        headers = ({"Content-Type": "application/json",
                    "Accept": "application/json"} if body_field
                   else ica_headers(api_key, header, prefix))
        body = ica_body(style, model, "Reply with the single word OK.",
                        "Say OK.", max_tokens)
        if body_field:
            body = {**body, body_field: api_key}
        try:
            response = requests.post(url, headers=headers, json=body,
                                     timeout=60)
        except Exception as exc:  # noqa: BLE001 - network shape is the subject
            return None, f"{type(exc).__name__}: {exc}"
        return response, None

    def say(message):
        if verbose:
            print(message)

    def read(response):
        try:
            return response.json()
        except ValueError:
            return response.text

    def succeed(path, header, prefix, style, response, body_field=None):
        """Confirm a 200 is actually readable before declaring victory."""
        try:
            text = extract_ica_text(read(response))
        except LLMError as exc:
            say(f"    200  responded, but the text location is unknown:\n"
                f"         {exc}")
            return None
        say(f"    200  -> {text[:60]!r}")
        found = {"ICA_INVOKE_PATH": path, "ICA_REQUEST_STYLE": style}
        if body_field:
            found["ICA_AUTH_BODY_FIELD"] = body_field
        else:
            found["ICA_AUTH_HEADER"] = header
            found["ICA_AUTH_PREFIX"] = prefix
        return found

    # ── Stage 1: which invoke path exists? ───────────────────────────────────
    say("  stage 1: invoke path")
    header, prefix = config.ICA_AUTH_CANDIDATES[0]
    live_paths: list[str] = []
    for path in config.ICA_PATH_CANDIDATES:
        response, error = attempt(path, header, prefix, "openai")
        label = ica_url(base, path, model) or base
        if error:
            say(f"    --   {label}  {error}")
            continue
        note = ""
        if response.status_code == 200:
            say(f"    200  {label}")
            found = succeed(path, header, prefix, "openai", response)
            if found:
                return found
            live_paths.insert(0, path)
            continue
        if looks_like_auth_error(response.text):
            note = "  <- route exists, credential rejected"
        say(f"    {response.status_code:<4} {label}{note}")
        if response.status_code != 404:
            live_paths.append(path)
    if not live_paths:
        say("  no invoke path responded with anything but 404.")
        return None

    path = live_paths[0]
    say(f"  using path: {ica_url(base, path, model) or base}")

    # ── Stage 2: where does the credential go? ───────────────────────────────
    # A response that is neither 404 nor an auth complaint means the credential
    # was probably accepted and something else was wrong — most likely the body
    # shape. Those placements are carried into stage 3 rather than discarded.
    say("  stage 2: credential placement")
    plausible: list[tuple] = []   # (header, prefix, body_field)

    def consider(response, header, prefix, body_field, label):
        if response.status_code == 200:
            return succeed(path, header, prefix, "openai", response,
                           body_field=body_field)
        if looks_like_auth_error(response.text):
            say(f"    {response.status_code:<4} {label}  credential rejected")
        else:
            say(f"    {response.status_code:<4} {label}  {response.text[:70]}")
            plausible.append((header, prefix, body_field))
        return None

    for header, prefix in config.ICA_AUTH_CANDIDATES:
        response, error = attempt(path, header, prefix, "openai")
        label = f"{header}: {prefix}<key>" if prefix else f"{header}: <key>"
        if error:
            say(f"    --   {label}  {error}")
            continue
        found = consider(response, header, prefix, None, label)
        if found:
            return found

    if not plausible:
        say("    no header accepted; trying the credential in the body")
        for field in config.ICA_AUTH_BODY_FIELDS:
            response, error = attempt(path, None, None, "openai",
                                      body_field=field)
            if error:
                say(f"    --   body.{field}  {error}")
                continue
            found = consider(response, None, None, field, f"body.{field}")
            if found:
                return found

    # ── Stage 3: which body shape does it accept? ────────────────────────────
    # Only reached when the credential looked acceptable somewhere. Limited to
    # the two best placements to keep the request count bounded.
    say("  stage 3: request body shape")
    placements = plausible[:2] or [(*config.ICA_AUTH_CANDIDATES[0], None)]
    for header, prefix, body_field in placements:
        where = f"body.{body_field}" if body_field else f"{header}"
        for style in config.ICA_STYLE_CANDIDATES[1:]:
            response, error = attempt(path, header, prefix, style,
                                      body_field=body_field, max_tokens=32)
            if error:
                say(f"    --   {style:<10} via {where}  {error}")
                continue
            if response.status_code == 200:
                found = succeed(path, header, prefix, style, response,
                                body_field=body_field)
                if found:
                    return found
            say(f"    {response.status_code:<4} {style:<10} via {where}  "
                f"{response.text[:60]}")

    say("")
    say("  Nothing produced a readable 200.")
    say("  If every attempt reported an invalid credential, the key itself is "
        "the problem rather than the wire format.")
    return None
