"""Connector input contracts and owner-triggered, read-only account checks."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import os
import re
import smtplib
import ssl
from uuid import UUID

from . import connector_vault as vault
from . import config, mail_digest
from .connector_vault import fingerprint
from . import inbox_sources as sources
from .connection_providers import NOTION_FIELDS, NOTION_STAGES, NOTION_VERSION

TOKEN = r"[A-Za-z0-9._~+/=%-]{8,4096}"
BOT = r"[0-9]{1,20}:[A-Za-z0-9_-]{10,100}"
ID = r"[1-9][0-9]{0,29}"
MAIL = r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}"
SMTP = {"gmail": ("smtp.gmail.com", "465", "implicit"),
        "office365": ("smtp.office365.com", "587", "starttls")}
CLIENT = r"[A-Za-z0-9._-]{1,200}\.apps\.googleusercontent\.com"


class Invalid(ValueError):
    """An input or setup error with an owner-safe message."""


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    pattern: str
    secret: bool = False
    default: str = ""
    options: tuple = ()

    def public(self):
        return {"name": self.name, "label": self.label, "secret": self.secret,
                "optional": bool(self.default), "options": list(self.options)}


def token(label="Access token", name="token", pattern=TOKEN):
    return Field(name, label, pattern, True)


# Field order also identifies the corresponding worker settings in vault.KEYS.
SPECS = {
    "x": ("X recent search", (token("App bearer token"),),
          "Run one recent search for hiring. This uses your X API read quota."),
    "instagram": ("Instagram hashtag intake", (token(), Field("user_id", "Professional account ID", ID)),
                  "Read the ID of your approved Instagram professional account. Hashtag access is checked during intake."),
    "telegram": ("Telegram intake", (token("Dedicated intake bot token", pattern=BOT),
                 Field("owner_id", "Owner Telegram user ID", r"[1-9][0-9]{0,19}")),
                 "Read the intake bot identity. Only direct forwards from the configured owner are collected."),
    "telegram_alerts": ("Telegram owner alerts", (token("Delivery bot token", pattern=BOT),
                        Field("chat_id", "Owner private chat ID", r"[1-9][0-9]{0,19}")),
                        "Read the bot identity and its configured private chat. Start the delivery bot from your account first."),
    "whatsapp": ("WhatsApp owner digest", (token(pattern=r"[A-Za-z0-9._~+/\-]{8,4096}=*"), Field("phone_id", "Business phone number ID", r"[0-9]{5,30}"),
                 Field("owner_number", "Owner WhatsApp number (with + and country code)", r"\+[1-9][0-9]{6,14}"),
                 Field("template", "Approved template (default roletrail_owner_digest)", r"[a-z0-9_]{1,128}", default="roletrail_owner_digest"),
                 Field("language", "Template language (default en_US)", r"[a-z]{2,3}(?:_[A-Z]{2})?", default="en_US"),
                 Field("version", "Graph version (default v27.0)", r"v[1-9][0-9]{0,2}\.0", default="v27.0")),
                 "Read the configured WhatsApp Business phone ID. Template approval and delivery need separate confirmation."),
    "email": ("Email owner digest", (Field("provider", "Mail service", r"gmail|office365", options=tuple(SMTP)),
              Field("owner", "Owner email address", MAIL), Field("username", "Login email address", MAIL),
              token("SMTP app password", "password", r"[^\x00-\x1f\x7f]{1,512}")),
              "Authenticate over TLS and issue SMTP NOOP. Your provider must allow SMTP password authentication."),
    "notion": ("Notion tracker", (token("Integration token", pattern=r"[A-Za-z0-9._~+/\-]{8,4096}=*"), Field("source_id", "Data source UUID", r"[A-Fa-f0-9-]{32,36}")),
               "Read the tracker schema and check required columns and stage options."),
    "gmail": ("Gmail label intake", (Field("client_id", "Google Desktop app client ID", CLIENT),
              token("Desktop app client secret", "client_secret")),
              "Read your Gmail profile using only gmail.readonly. Label intake is a separate action."),
}


def _check_available(provider):
    if provider == "x" and not config.X_SEARCH_ENABLED:
        raise Invalid(config.X_SEARCH_NOTICE)


def validate(provider, raw):
    _check_available(provider)
    specs = SPECS[provider][1]
    if not isinstance(raw, dict) or set(raw).difference(f.name for f in specs):
        raise Invalid("Check the submitted connector fields.")
    values = {}
    for f in specs:
        value = raw.get(f.name, "") or f.default
        if not isinstance(raw.get(f.name, ""), str) or len(value) > 4096 or not re.fullmatch(f.pattern, value, re.ASCII):
            raise Invalid(f"Check the field “{f.label}”.")
        values[f.name] = value
    if provider == "gmail":
        return values
    if provider == "notion":
        try:
            values["source_id"] = str(UUID(values["source_id"]))
        except ValueError:
            raise Invalid("Enter a valid Notion data source UUID.") from None
    if provider == "email":
        credentials = (*SMTP[values["provider"]], values["owner"], values["username"], values["password"])
    else:
        credentials = values.values()
    return dict(zip(vault.KEYS[provider], credentials, strict=True))


def effective(provider):
    if provider == "x" and not config.X_SEARCH_ENABLED:
        return {}
    saved = vault.account(provider)
    if saved:
        return saved
    if provider == "gmail":
        try:
            data = sources.google_credentials("JOBFINDER_GMAIL_OAUTH_FILE")
            keys = ("client_id", "client_secret", "refresh_token")
            if isinstance(data, dict) and all(sources._token(data.get(k)) for k in keys):
                return {k: data[k] for k in keys}
        except sources.InboxProblem:
            pass
        return {}
    keys = vault.KEYS[provider]
    env = [os.environ.get(key, "") for key in keys]
    if provider == "email":
        host, port, mode, owner, username, password = env
        for name, triple in SMTP.items():
            mode = mode or "implicit"
            if (host, port or ("465" if mode == "implicit" else "587"), mode) == triple:
                fields = dict(provider=name, owner=owner, username=username or owner, password=password)
                break
        else:
            # Keep custom SMTP accounts usable via the CLI. Browser probes only
            # contact pinned mail services, even when a private .env names a host.
            try:
                legacy = mail_digest.Settings.load()
                return dict(zip(keys, (legacy.host, str(legacy.port), legacy.tls, legacy.owner,
                                       legacy.username, legacy.password), strict=True))
            except mail_digest.MailError:
                return {}
    else:
        fields = {f.name: value for f, value in zip(SPECS[provider][1], env, strict=True)}
    try:
        return validate(provider, fields)
    except Invalid:
        return {}


def auth_snapshot(provider):
    """Read effective credentials once, including contents of a private Gmail grant file."""
    with vault.unpinned():
        return effective(provider)


@contextmanager
def identity_guard(provider, expected):
    """Serialize locally managed account replacement with a collector or probe commit."""
    with vault.serialized():
        current = auth_snapshot(provider)
        yield bool(current) and fingerprint(current) == expected


def status(provider):
    if provider == "x" and not config.X_SEARCH_ENABLED:
        return {"id": provider, "label": "X search · V2", "verify_supported": False, "fields": [],
                "oauth": False, "configured": False, "managed": bool(vault.account(provider)),
                "verification": "disabled", "checked_at": None, "check_description": config.X_SEARCH_NOTICE}
    label, fields, scope = SPECS[provider]
    data = effective(provider)
    key = fingerprint(data, initialize=False) if data else None
    checked = vault.receipt(provider, key) if key else None
    supported = provider != "email" or not data or smtp_supported(data)
    if not supported:
        scope = "Your terminal configuration uses a custom SMTP server. Browser checks support Gmail and Microsoft 365."
    return {"id": provider, "label": label, "verify_supported": supported, "fields": [f.public() for f in fields],
            "oauth": provider == "gmail", "configured": bool(data), "managed": bool(vault.account(provider)),
            "verification": checked[0] if checked else "untested",
            "checked_at": checked[1] if checked else None, "check_description": scope}


def smtp_supported(values):
    return tuple(values[key] for key in vault.KEYS["email"][:3]) in SMTP.values()


def smtp_probe(values):
    host, port, mode, _, username, password = (values[k] for k in vault.KEYS["email"])
    if not smtp_supported(values):
        raise Invalid("Select a supported SMTP provider.")
    ctx = ssl.create_default_context()
    if mode == "implicit":
        smtp = smtplib.SMTP_SSL(host, int(port), context=ctx, timeout=12)
    else:
        smtp = smtplib.SMTP(host, int(port), timeout=12)
    try:
        if mode == "starttls":
            smtp.starttls(context=ctx)
        smtp.login(username, password)
        return smtp.noop()[0] == 250
    finally:
        smtp.close()


def probe(provider, values):
    _check_available(provider)
    http = sources.request
    if provider == "email":
        return smtp_probe(values)
    if provider == "gmail":
        token = sources.google_access_token(http, "JOBFINDER_GMAIL_OAUTH_FILE", sources.GMAIL_SCOPE)
        data = http("Gmail", "GET", sources.GMAIL + "/profile", params={"fields": "historyId"},
                    headers={"Authorization": "Bearer " + token})
        return bool(re.fullmatch(r"[0-9]+", str(data.get("historyId", ""))))
    keys = vault.KEYS[provider]
    token = values[keys[0]]
    headers = {"Authorization": "Bearer " + token}
    if provider == "x":
        data = http("X", "GET", sources.X_SEARCH, headers=headers, params={"query": "hiring", "max_results": 10})
        count = data.get("meta", {}).get("result_count")
        return not data.get("errors") and type(count) is int and count >= 0
    if provider in {"telegram", "telegram_alerts"}:
        endpoint = f"{sources.TELEGRAM}/bot{token}"
        data = http("Telegram", "GET", endpoint + "/getMe")
        if not (data.get("ok") is True and data.get("result", {}).get("is_bot") is True
                and str(data["result"].get("id")) == token.partition(":")[0]):
            return False
        if provider == "telegram":
            return True
        chat = http("Telegram", "GET", endpoint + "/getChat", params={"chat_id": values[keys[1]]})
        return (chat.get("ok") is True and chat.get("result", {}).get("type") == "private"
                and str(chat["result"].get("id")) == values[keys[1]])
    if provider == "notion":
        headers["Notion-Version"] = NOTION_VERSION
        data = http("Notion", "GET", "https://api.notion.com/v1/data_sources/" + values[keys[1]], headers=headers)
        properties = data.get("properties", {})
        if not all(properties.get(name, {}).get("type") == kind for name, kind in NOTION_FIELDS.items()):
            return False
        return set(NOTION_STAGES).issubset({item["name"] for item in properties["Stage"]["select"]["options"]})
    account = values[keys[1]]
    base = sources.INSTAGRAM_GRAPH if provider == "instagram" else "https://graph.facebook.com/" + values[keys[-1]]
    result = http(SPECS[provider][0], "GET", base + "/" + account, headers=headers, params={"fields": "id"})
    return result.get("id") == account


def verify(provider):
    _check_available(provider)
    with vault.serialized():
        values = auth_snapshot(provider)
        if not values:
            raise Invalid("First configure this connector on this device.")
        if provider == "email" and not smtp_supported(values):
            raise Invalid("Check custom SMTP services from your terminal.")
        ticket = vault.begin_probe(provider)
    try:
        with vault.using(provider, values):
            ok = probe(provider, values)
    except (sources.InboxProblem, OSError, smtplib.SMTPException, ValueError, KeyError, TypeError, AttributeError):
        # Provider errors can include tokens or private account metadata.
        ok = False
    key = fingerprint(values)
    with identity_guard(provider, key) as current:
        if current:
            vault.record(provider, key, ticket, "verified" if ok else "failed",
                         datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return status(provider)
