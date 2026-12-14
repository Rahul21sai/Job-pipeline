"""Small bounded clients for explicitly selected personal intake sources."""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import requests

from . import config, connector_vault, mail_import
from .inbox_calendar import InboxProblem

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GOOGLE_OAUTH = "https://oauth2.googleapis.com/token"
X_SEARCH = "https://api.x.com/2/tweets/search/recent"
TELEGRAM = "https://api.telegram.org"
INSTAGRAM_GRAPH = "https://graph.facebook.com/v25.0"
MAX_RESPONSE = 3_000_000


def request(provider, method, url, **kwargs):
    """Request only caller-constructed official API URLs, with no redirects or ambient auth."""
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.request(
                method, url, allow_redirects=False, timeout=(5, 15), stream=True, **kwargs
            ) as response:
                code = response.status_code
                if not 200 <= code < 300:
                    raise InboxProblem(f"{provider} returned HTTP {code}. Check access and quota.")
                payload = bytearray()
                for chunk in response.iter_content(32_768):
                    payload.extend(chunk)
                    if len(payload) > MAX_RESPONSE:
                        raise InboxProblem(f"{provider} response exceeded the intake size limit.")
        data = json.loads(payload)
    except requests.RequestException:
        raise InboxProblem(f"{provider} could not be reached.") from None
    except (ValueError, RecursionError) as error:
        if isinstance(error, InboxProblem):
            raise
        raise InboxProblem(f"{provider} returned an unreadable response.") from None
    if not isinstance(data, dict):
        raise InboxProblem(f"{provider} returned an unexpected response.")
    return data


def _token(raw):
    return isinstance(raw, str) and re.fullmatch(r"[A-Za-z0-9._~+/=%-]{8,4096}", raw)


def google_credentials(variable):
    if variable == "JOBFINDER_GMAIL_OAUTH_FILE":
        managed = connector_vault.account("gmail")
        if managed is not None:
            return managed
    path = os.getenv(variable)
    if not path:
        raise InboxProblem(f"Set {variable} to a private OAuth credential JSON file.")
    try:
        file_path = Path(path).expanduser()
        if not file_path.is_file():
            raise OSError
        with file_path.open("rb") as file:
            mode = os.fstat(file.fileno()).st_mode
            if not stat.S_ISREG(mode):
                raise OSError
            if os.name == "posix" and mode & (stat.S_IRWXG | stat.S_IRWXO):
                raise InboxProblem(f"Restrict {variable} to owner-only permissions (chmod 600).")
            raw = file.read(16_385)
        if len(raw) > 16_384:
            raise ValueError
        credentials = json.loads(raw)
    except InboxProblem:
        raise
    except (OSError, ValueError, RecursionError):
        raise InboxProblem(f"Could not read valid private credential JSON from {variable}.") from None
    return credentials


def google_access_token(http, variable, scope):
    credentials = google_credentials(variable)
    keys = ("client_id", "client_secret", "refresh_token")
    if not isinstance(credentials, dict) or not all(_token(credentials.get(key)) for key in keys):
        raise InboxProblem(f"{variable} needs a client ID, client secret and refresh token.")
    form = {key: credentials[key] for key in keys}
    form.update(grant_type="refresh_token", scope=scope)
    response = http("Google OAuth", "POST", GOOGLE_OAUTH, data=form)
    granted, token = response.get("scope"), response.get("access_token")
    if (
        not isinstance(granted, str)
        or granted.split() != [scope]
        or str(response.get("token_type", "")).casefold() != "bearer"
        or not _token(token)
    ):
        raise InboxProblem("Google OAuth did not return a bearer token with exactly the expected scope.")
    return token


def _records(data, key, limit, provider):
    value = data.get(key, [])
    if not isinstance(value, list) or len(value) > limit or not all(isinstance(row, dict) for row in value):
        raise InboxProblem(f"{provider} returned an unexpected result list.")
    return value


def gmail_messages(http, label, limit, token):
    if not label or len(label) > 225 or any(ord(ch) < 32 or ord(ch) == 127 for ch in label):
        raise InboxProblem("Choose the exact name of a custom Gmail label.")
    headers = {"Authorization": f"Bearer {token}"}
    data = http("Gmail", "GET", GMAIL + "/labels", headers=headers, params={"fields": "labels(id,name,type)"})
    names = [
        row.get("id") for row in _records(data, "labels", 10_000, "Gmail")
        if row.get("name") == label and row.get("type") == "user"
    ]
    if len(names) != 1 or not isinstance(names[0], str) or not re.fullmatch(r"Label_[0-9]{1,30}", names[0]):
        raise InboxProblem("The custom Gmail label was not found on the authorized account.")
    label_id = names[0]
    data = http(
        "Gmail", "GET", GMAIL + "/messages", headers=headers,
        params={"labelIds": label_id, "maxResults": limit, "includeSpamTrash": "false",
                "fields": "messages(id),nextPageToken"},
    )
    results = []
    ids = set()
    for row in _records(data, "messages", limit, "Gmail"):
        uid = row.get("id")
        if not isinstance(uid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", uid):
            raise InboxProblem("Gmail returned an invalid message identifier.")
        if uid in ids:
            continue
        ids.add(uid)
        message = http(
            "Gmail", "GET", GMAIL + "/messages/" + uid, headers=headers,
            params={"format": "raw", "fields": "raw,labelIds"},
        )
        if not isinstance(message.get("labelIds"), list) or label_id not in message["labelIds"]:
            raise InboxProblem("A message changed labels during intake. Preview the source again.")
        encoded = message.get("raw")
        if not isinstance(encoded, str) or len(encoded) > 4 * ((mail_import.MAX_BYTES + 2) // 3):
            raise InboxProblem("Gmail returned a message outside the allowed size.")
        try:
            if not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", encoded):
                raise ValueError
            raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        except (ValueError, binascii.Error):
            raise InboxProblem("Gmail returned an invalid message encoding.") from None
        results.append(raw)
    return results, bool(data.get("nextPageToken"))


@dataclass(frozen=True)
class Signal:
    platform: str
    url: str
    kind: str = "social"


def public_link(raw):
    """Admit direct job links and public post routes. Only stable IDs survive."""
    if not isinstance(raw, str) or len(raw) > 3072 or re.search(r"[\s\\\x00-\x1f\x7f]", raw):
        return None
    if posting := mail_import.posting_url(raw):
        return Signal(*posting, kind="other")
    try:
        parsed = urlsplit(raw.rstrip(".,;)]}"))
        h = parsed.hostname
        path = parsed.path.rstrip("/")
        if (
            parsed.scheme != "https" or not h or parsed.port not in (None, 443)
            or parsed.username is not None or parsed.password is not None
        ):
            return None
    except ValueError:
        return None
    if h in {"x.com", "www.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"}:
        match = re.fullmatch(r"/(?:[A-Za-z0-9_]{1,15}/status|i/(?:web/)?status)/([0-9]{1,25})", path)
        if match:
            return Signal("X", f"https://x.com/i/web/status/{match[1]}")
    if h in {"instagram.com", "www.instagram.com"}:
        match = re.fullmatch(r"/(p|reel|tv)/([A-Za-z0-9_-]{5,30})", path)
        if match:
            return Signal("Instagram", f"https://www.instagram.com/{match[1]}/{match[2]}/")
    if h in {"linkedin.com", "www.linkedin.com", "in.linkedin.com"}:
        match = re.fullmatch(r"/feed/update/urn:li:(activity|ugcPost|share):([0-9]{10,25})", path)
        if not match:
            match = re.fullmatch(
                r"/posts/[A-Za-z0-9_-]{1,350}[-_](activity|ugcPost|share)-([0-9]{10,25})(?:-[A-Za-z0-9_-]{1,40})?",
                path,
            )
        if match:
            return Signal("LinkedIn", f"https://www.linkedin.com/feed/update/urn:li:{match[1]}:{match[2]}/")
    if h == "t.me":
        match = re.fullmatch(r"/(?:s/)?([A-Za-z][A-Za-z0-9_]{4,31})/([0-9]{1,15})", path)
        if match:
            return Signal("Telegram", f"https://t.me/{match[1].lower()}/{match[2]}")
    return None


def collect(candidates):
    items = {}
    for index, raw in enumerate(candidates, 1):
        if index > mail_import.MAX_CANDIDATES:
            raise InboxProblem("Too many link candidates. Choose a smaller intake batch.")
        if signal := public_link(raw):
            items[signal.url] = signal
    return tuple(items.values())


def text_links(value):
    if isinstance(value, str):
        yield from (match[0] for match in mail_import.URL.finditer(value))


def x_signals(http, query, limit):
    if not config.X_SEARCH_ENABLED:
        raise InboxProblem(config.X_SEARCH_NOTICE)
    token = config.env("JOBFINDER_X_BEARER_TOKEN")
    if not _token(token):
        raise InboxProblem("Set JOBFINDER_X_BEARER_TOKEN to an authorized X API bearer token.")
    if not query.strip() or len(query) > 512 or any(ord(ch) < 32 or ord(ch) == 127 for ch in query):
        raise InboxProblem("Enter an X recent search query between 1 and 512 characters.")
    data = http(
        "X API", "GET", X_SEARCH, headers={"Authorization": f"Bearer {token}"},
        params={"query": query, "max_results": limit, "tweet.fields": "entities"},
    )
    rows = _records(data, "data", limit, "X API")
    candidates = []
    for row in rows:
        uid = row.get("id")
        if isinstance(uid, str) and re.fullmatch(r"[0-9]{1,25}", uid):
            candidates.append(f"https://x.com/i/web/status/{uid}")
        entities = row.get("entities")
        if isinstance(entities, dict):
            for entity in _records(entities, "urls", 100, "X API"):
                candidates.extend((entity.get("unwound_url"), entity.get("expanded_url")))
        candidates.extend(text_links(row.get("text")))
    return collect(candidates)


@connector_vault.snapshot("instagram")
def instagram_signals(http, hashtag, limit):
    token = config.env("JOBFINDER_INSTAGRAM_ACCESS_TOKEN")
    user = config.env("JOBFINDER_INSTAGRAM_USER_ID", "")
    if not _token(token) or not re.fullmatch(r"[1-9][0-9]{0,29}", user):
        raise InboxProblem("Set JOBFINDER_INSTAGRAM_ACCESS_TOKEN and JOBFINDER_INSTAGRAM_USER_ID.")
    hashtag = hashtag.removeprefix("#")
    if not re.fullmatch(r"[\w]{1,100}", hashtag):
        raise InboxProblem("Enter a single Instagram hashtag without spaces.")
    headers = {"Authorization": f"Bearer {token}"}
    data = http(
        "Instagram", "GET", INSTAGRAM_GRAPH + "/ig_hashtag_search",
        headers=headers, params={"user_id": user, "q": hashtag},
    )
    rows = _records(data, "data", 1, "Instagram")
    if not rows:
        return ()
    tag = rows[0].get("id")
    if not isinstance(tag, str) or not re.fullmatch(r"[1-9][0-9]{0,29}", tag):
        raise InboxProblem("Instagram returned an unexpected hashtag identifier.")
    data = http(
        "Instagram", "GET", f"{INSTAGRAM_GRAPH}/{tag}/recent_media",
        headers=headers, params={"user_id": user, "fields": "permalink", "limit": limit},
    )
    signals = collect(row.get("permalink") for row in _records(data, "data", 50, "Instagram")[:limit])
    return tuple(signal for signal in signals if signal.platform == "Instagram")


@connector_vault.snapshot("telegram")
def telegram_signals(http, limit):
    token = config.env("JOBFINDER_TELEGRAM_INTAKE_TOKEN", "")
    owner = config.env("JOBFINDER_TELEGRAM_OWNER_ID", "")
    if not re.fullmatch(r"[0-9]{1,20}:[A-Za-z0-9_-]{10,100}", token):
        raise InboxProblem("Set JOBFINDER_TELEGRAM_INTAKE_TOKEN to a dedicated bot token.")
    if not re.fullmatch(r"[1-9][0-9]{0,19}", owner):
        raise InboxProblem("Set JOBFINDER_TELEGRAM_OWNER_ID to your numeric Telegram user ID.")
    data = http(
        "Telegram", "GET", f"{TELEGRAM}/bot{token}/getUpdates",
        params={"limit": limit, "timeout": 0},
    )
    if data.get("ok") is not True or "result" not in data:
        raise InboxProblem("Telegram did not return a readable bot inbox.")
    candidates = []
    for row in _records(data, "result", limit, "Telegram"):
        message = row.get("message")
        if not isinstance(message, dict):
            continue
        chat, sender = message.get("chat"), message.get("from")
        owner_id = int(owner)
        if not (
            isinstance(chat, dict) and chat.get("type") == "private" and chat.get("id") == owner_id
            and isinstance(sender, dict) and sender.get("id") == owner_id
            and sender.get("is_bot") is False
        ):
            continue
        for field in ("text", "caption"):
            candidates.extend(text_links(message.get(field)))
        for field in ("entities", "caption_entities"):
            for entity in _records(message, field, 100, "Telegram"):
                if entity.get("type") == "text_link":
                    candidates.append(entity.get("url"))
        origin = message.get("forward_origin")
        if isinstance(origin, dict) and origin.get("type") == "channel":
            channel, post = origin.get("chat"), origin.get("message_id")
            if isinstance(channel, dict) and channel.get("type") == "channel" and type(post) is int:
                candidates.append(f"https://t.me/{channel.get('username', '')}/{post}")
    return collect(candidates)
