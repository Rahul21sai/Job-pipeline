"""Push notification for the rare eligible requisition, plus the daily digest.

Why push at all: an opening at this level is a *rare event*. Visa India had
exactly one requisition at <=2 YOE out of 45 engineering reqs. So the latency
between the scan finding it and the candidate reading it has to be hours, not "next
time I open the tool". The digest is scheduled for 08:30 IST because peak
recruiter activity on Indian portals is 9-11 AM.

Why Telegram rather than SMTP: there is no mail configuration to get wrong, it
is free, and it pushes to a phone. `send` is best-effort by contract - see its
docstring.

There is deliberately no separate "immediate alert" formatter. A single new
requisition is `format_digest([row], [], when=...)`; one code path means one
thing to keep correct.

Rows come from `store.list_by_eligibility` / `store.newly_eligible` and are
`sqlite3.Row` or plain dicts, so every field read goes through `_value` and
indexes with `[]`. Attribute access on a `sqlite3.Row` raises.
"""
from __future__ import annotations

import json

from . import config, connector_vault, eligibility, market
from .profile import search_preferences_path, search_settings

API_ROOT = "https://api.telegram.org"

# Telegram rejects a sendMessage body longer than this. It is a hard protocol
# limit, not a style preference, so format_digest treats it as a cap to fit
# inside rather than a target to grow towards.
TELEGRAM_LIMIT = 4096

# Local to this module rather than config.py: config.py is owned by another
# task in this phase, and a notification timeout has no other caller.
TIMEOUT = 15

# Longest reason string carried into a digest line. The reasons list exists to
# explain a bucket in a glance; the full text is in `jf eligible`.
REASON_CHARS = 110

#: Locations are truncated in the digest. Some boards return every city a
#: posting covers: one live row listed 15 Delhi-area names at 188 characters,
#: which is 4.6% of the whole 4096-character message spent on one field. The
#: first city is what a person needs to decide whether to read on; the rest is
#: on the posting.
LOCATION_CHARS = 44

FOOTER = "Full list: jf eligible"

# An empty digest is the *normal* case, not an error. If a quiet day reads like
# a failure it trains him to ignore the message, and then it fails on the one
# day that matters.
QUIET_DAY = (
    "Nothing matched you today, and nothing needs your look.\n\n"
    "The scan ran and the boards were quiet. An opening at your level is rare "
    "- Visa India had 1 of 45 - so most days read exactly like this one."
)


# ── row access ───────────────────────────────────────────────────────────────
def _value(row, key, default=None):
    """Read one field from a sqlite3.Row or a dict.

    sqlite3.Row raises IndexError for an unknown key and a dict raises
    KeyError, so both are caught. A missing column is normal: the digest is
    also fed rows from tests and from callers that select a subset.
    """
    try:
        value = row[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if value is None else value


def _text(row, key, default="") -> str:
    value = _value(row, key)
    return default if value is None else str(value).strip()


def _reason_list(row) -> list[str]:
    """eligibility_reasons as a list, whether stored as one or as JSON."""
    value = _value(row, "eligibility_reasons")
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value]
    text = str(value or "").strip()
    parts = [text] if text else []
    if text.startswith("[") and text.endswith("]"):
        try:
            loaded = json.loads(text)
        except ValueError:
            loaded = None
        if isinstance(loaded, list):
            parts = [str(item).strip() for item in loaded]
    return parts


#: Wording for a verdict whose years evidence came from the classifier rather
#: than from the posting. One phrase, three uses: the title-line mark here, the
#: suffix `eligibility._plain` puts on the years chip, and the thing `_reasons`
#: strips so the caveat is not printed twice in one four-line block. The title
#: line is the copy that stays, because the reason line can be truncated away.
#: `test_the_inference_phrase_matches_what_eligibility_emits` fails if the two
#: modules drift, which is the only way the strip below can silently stop
#: working.
INFERRED_PHRASE = "AI's read, not stated"
INFERRED_MARK = f"[{INFERRED_PHRASE}]"
_INFERENCE_SUFFIX = f" — {INFERRED_PHRASE}"


def _reasons(row) -> str:
    """The reasons in plain language, joined and truncated for one digest line.

    Translated through `eligibility.explain` rather than printed raw. The stored
    reasons are an audit trail - "requires 2y, has 0.9y from employment start" -
    and this message is read on a phone by someone deciding whether to open the
    posting. Going through `explain` is also what stops the digest and the web
    page from describing the same verdict in two different vocabularies.
    """
    checks = eligibility.explain(_reason_list(row))
    parts = [check["text"].replace(_INFERENCE_SUFFIX, "") for check in checks]
    joined = "; ".join(part for part in parts if part)
    if len(joined) > REASON_CHARS:
        joined = joined[: REASON_CHARS - 1].rstrip() + "."
    return joined


def _short_location(row) -> str:
    """The location, trimmed at a comma so a truncation reads as a place."""
    location = _text(row, "location")
    if len(location) <= LOCATION_CHARS:
        return location
    head = location[:LOCATION_CHARS]
    cut = head.rfind(",")
    if cut > LOCATION_CHARS // 2:
        head = head[:cut]
    return head.rstrip(" ,") + " +more"


def _fit(row) -> str:
    score = _value(row, "fit_score")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return ""
    return f"fit {score:.0f}"


# ── digest ───────────────────────────────────────────────────────────────────
def _eligible_block(index: int, row) -> str:
    company = _text(row, "company") or "?"
    title = _text(row, "title") or "?"
    # A verdict whose years evidence came from the model rather than from the
    # posting is marked. Both kinds are legitimately eligible, but they are not
    # equally strong, and the difference belongs where the verdict is read
    # rather than buried in the reason text. On the first live run 8 of 29
    # eligible rested on inference, and all 8 were postings that listed
    # "experience with X" as a skill while stating no years at all.
    # Same words the web UI puts on the chip - see INFERRED_PHRASE. Two
    # phrasings for one fact is how a reader ends up thinking they are two.
    mark = f" {INFERRED_MARK}" if eligibility.rests_on_inference(
        _reason_list(row)) else ""
    lines = [f"{index}. {company} - {title}{mark}"]

    meta = [part for part in (_short_location(row), _fit(row)) if part]
    if meta:
        lines.append(f"   {' | '.join(meta)}")

    reasons = _reasons(row)
    if reasons:
        lines.append(f"   why: {reasons}")

    url = _text(row, "url")
    if url:
        lines.append(f"   {url}")
    if _text(row, "source").partition(":")[0] == "himalayas":
        lines.append(f"   Himalayas {market.HIMALAYAS_URL}")
    return "\n".join(lines)


def _eyeball_line(row) -> str:
    parts = [_text(row, "company") or "?", _text(row, "title") or "?"]
    location = _text(row, "location")
    if location:
        parts.append(location)
    if _text(row, "source").partition(":")[0] == "himalayas":
        parts.append(f"Himalayas {market.HIMALAYAS_URL}")
    return "- " + " - ".join(parts)


def _take(blocks: list[str], budget: int, noun: str,
          sep: str) -> tuple[list[str], int, int]:
    """Fill up to `budget` characters, then say how many were left out.

    Truncation is the feature. Dumping the whole board reproduces exactly the
    problem this system exists to solve - scrolling 7,000 postings is how an
    eligible req gets missed - so the list is cut and the count is kept.

    `used` is the exact length of sep.join(kept), so the caller's remaining
    budget stays honest across two sections.
    """
    kept: list[str] = []
    used = 0
    for position, block in enumerate(blocks):
        remaining = len(blocks) - position
        more = f"... {remaining} more {noun} not shown"
        joined = len(sep) if kept else 0
        if used + joined + len(block) + len(sep) + len(more) > budget:
            kept.append(more)
            return kept, used + joined + len(more), position
        kept.append(block)
        used += joined + len(block)
    return kept, used, len(blocks)


def _bounded_block(block, row):
    """A single malformed listing must not prevent later jobs from surfacing."""
    if len(block) <= 1500:
        return block
    return (f"{_text(row, 'company')[:32]} - {_text(row, 'title')[:60]} "
            f"(see job #{_text(row, 'id')} in RoleTrail)")


def format_digest(eligible: list, needs_eyeball: list, *, when: str,
                  limit: int = TELEGRAM_LIMIT) -> str:
    """One message: eligible first, then a compact needs-eyeball list."""
    return digest_page(eligible, needs_eyeball, when=when, limit=limit)[0]


def digest_page(eligible: list, needs_eyeball: list, *, when: str,
                limit: int = TELEGRAM_LIMIT, coverage: str = "") -> tuple[str, list]:
    """Return the capped text and only the assessments shown in that message."""
    preferences, _ = search_settings(search_preferences_path())
    eligible = [row for row in eligible or []
                if eligibility.matches_target_title(_text(row, "title"), preferences)]
    eyeball = [row for row in needs_eyeball or []
               if eligibility.matches_target_title(_text(row, "title"), preferences)]

    # Plain language, matching the web UI: "eligible" and "to eyeball" are the
    # gate's internal bucket names, and this message is read on a phone at
    # 08:30 by someone who has not opened the code that day.
    header = (f"RoleTrail - {when}\n"
              f"{len(eligible)} match you, {len(eyeball)} need your look")
    if coverage:
        header += "\n" + coverage

    if not eligible and not eyeball:
        note = "No new saved matches to show." if coverage else QUIET_DAY
        return f"{header}\n\n{note}"[:limit], []

    sections: list[str] = []
    shown = []
    # The totals in the header and the footer must survive truncation, so they
    # are charged against the budget before any requisition is. The 6 covers
    # the three blank-line joins between header, the two sections and footer.
    budget = limit - len(header) - len(FOOTER) - 6
    # Keep room for the eyeball heading, one line and its own "N more" line, so
    # a flood of eligible rows cannot silently delete the second section.
    reserve = 200 if eyeball else 0

    if eligible:
        heading = "JOBS THAT MATCH YOU"
        kept, used, count = _take(
            [_bounded_block(_eligible_block(i, row), row) for i, row in enumerate(eligible, 1)],
            max(0, budget - reserve - len(heading) - 1), "matches", "\n\n")
        shown.extend(eligible[:count])
        if kept:
            sections.append(heading + "\n" + "\n\n".join(kept))
            budget -= len(heading) + 1 + used

    if eyeball:
        heading = "NEED YOUR LOOK (years not stated)"
        kept, _, count = _take(
            [_bounded_block(_eyeball_line(row), row) for row in eyeball],
            max(0, budget - len(heading) - 1), "to check", "\n")
        shown.extend(eyeball[:count])
        if kept:
            sections.append(heading + "\n" + "\n".join(kept))

    text = "\n\n".join([header, *sections, FOOTER])
    if len(text) > limit:
        # Unreachable with the default limit; kept because the cap is a
        # protocol constraint and "mostly under 4096" is not a cap.
        return f"{header}\n\n{FOOTER}"[:limit], []
    return text, shown


# ── delivery ─────────────────────────────────────────────────────────────────
def _setting(cfg, name: str) -> str:
    """Telegram keys are absent from config.py until they are wired in, so a
    missing attribute must read as unconfigured rather than raising."""
    if cfg is config and (managed := connector_vault.setting(name)) is not None:
        return managed
    return str(getattr(cfg, name, "") or "").strip()


def configured(cfg) -> bool:
    return bool(_setting(cfg, "TELEGRAM_BOT_TOKEN")
                and _setting(cfg, "TELEGRAM_CHAT_ID"))


def _post(url: str, payload: dict) -> bool:
    """POST, and report whether Telegram actually accepted the message.

    Status alone is not enough: the API answers 200 with {"ok": false} for a
    chat the bot cannot write to, which would otherwise read as delivered.
    """
    import requests

    response = requests.post(url, json=payload, timeout=TIMEOUT)
    if response.status_code != 200:
        return False
    try:
        return bool(response.json().get("ok"))
    except ValueError:
        return False


def send(text: str, cfg) -> bool:
    """Push one message. Returns False on any failure and never raises.

    A scan persists its eligibility results *before* notifying, so a dead
    network, a revoked bot token or a typo in the chat id must degrade to "not
    delivered" and never turn a successful scan into a crash. The caller
    retries; nothing is lost.
    """
    try:
        with connector_vault.snapshot("telegram_alerts"):
            token = _setting(cfg, "TELEGRAM_BOT_TOKEN")
            chat = _setting(cfg, "TELEGRAM_CHAT_ID")
        if not token or not chat:
            return False
        payload = {
            "chat_id": chat,
            "text": (text or "")[:TELEGRAM_LIMIT],
            "disable_web_page_preview": True,
        }
        return bool(_post(f"{API_ROOT}/bot{token}/sendMessage", payload))
    except Exception:  # noqa: BLE001 - not raising is this function's contract
        return False
