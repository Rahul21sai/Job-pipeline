"""Transport and payload handling for the opt-in Notion and Meta connections."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import re
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

import requests

from . import config, connector_vault, store
from .discover.base import canonical_job_url

NOTION_VERSION = "2026-12-01"
NOTION_FIELDS = {
    "Role": "title",
    "RoleTrail ID": "rich_text",
    "Company": "rich_text",
    "Stage": "select",
    "Posting": "url",
    "Applied": "date",
    "Follow-up": "date",
}
NOTION_STAGES = tuple(value.title() for value in store.OUTCOMES)
POSTING_QUERY_KEYS = {
    "career_job_req_id", "currentjobid", "gh_jid", "jid", "job", "job_id", "jobid",
    "jobkey", "positionid", "reqid", "requisition_id", "requisitionid", "vacancyid",
}
INDEED_HOSTS = {"indeed.com", "www.indeed.com", "in.indeed.com", "uk.indeed.com", "ca.indeed.com"}


class IntegrationError(Exception):
    """An error safe for the local terminal and scheduler log."""


class RequestRejected(IntegrationError):
    """The provider definitively rejected this HTTP request."""


class OutcomeUnknown(IntegrationError):
    """The provider could have accepted a write before the failure."""


def _env(name, default=""):
    return config.env(name, default).strip()


def opted_in(name):
    return _env(name).lower() in {"1", "true", "yes", "on"}


def _match(name, pattern, default=""):
    value = _env(name, default)
    if not re.fullmatch(pattern, value):
        raise IntegrationError(f"Check {name} in your private environment.")
    return value


def _token(name):
    return _match(name, r"[A-Za-z0-9._~+/\-]+=*")


def _uuid(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise IntegrationError("Notion did not supply a valid page or data source ID.") from None


@dataclass(frozen=True)
class NotionSettings:
    token: str = field(repr=False)
    source: str = field(repr=False)

    @classmethod
    @connector_vault.snapshot("notion")
    def load(cls):
        try:
            source = _uuid(_env("JF_NOTION_DATA_SOURCE_ID"))
        except IntegrationError:
            raise IntegrationError("Set JF_NOTION_DATA_SOURCE_ID to a data source UUID.") from None
        return cls(_token("JF_NOTION_TOKEN"), source)


@dataclass(frozen=True)
class WhatsAppSettings:
    token: str = field(repr=False)
    phone_id: str = field(repr=False)
    owner_number: str = field(repr=False)
    template: str
    language: str
    graph_version: str

    @classmethod
    @connector_vault.snapshot("whatsapp")
    def load(cls):
        return cls(
            _token("JF_WHATSAPP_TOKEN"),
            _match("JF_WHATSAPP_PHONE_NUMBER_ID", r"[0-9]{5,30}"),
            _match("JF_WHATSAPP_OWNER_NUMBER", r"\+[1-9][0-9]{6,14}")[1:],
            _match("JF_WHATSAPP_TEMPLATE", r"[a-z0-9_]{1,128}", "roletrail_owner_digest"),
            _match("JF_WHATSAPP_TEMPLATE_LANG", r"[a-z]{2,3}(?:_[A-Z]{2})?", "en_US"),
            _match("JF_WHATSAPP_GRAPH_VERSION", r"v[1-9][0-9]{0,2}\.0", "v27.0"),
        )


def private_http():
    session = requests.Session()
    # Use only the configured bearer token. Requests would otherwise allow
    # .netrc to replace it and environment settings to proxy the request.
    session.trust_env = False
    return session


def provider_json(http, method, url, *, label, headers, data=None, params=None):
    try:
        response = http.request(
            method, url, headers=headers, json=data, params=params, timeout=(5, 20),
            allow_redirects=False,
        )
    except requests.RequestException:
        raise OutcomeUnknown(f"{label} did not acknowledge the request.") from None

    status = response.status_code
    if status in {401, 403}:
        raise RequestRejected(f"{label} rejected authorization. Check private credentials and permissions.")
    if status == 404:
        raise RequestRejected(f"{label} could not find the configured resource. Check its ID and permissions.")
    if status == 429:
        raise RequestRejected(f"{label} rate-limited the request. Retry after waiting.")
    if status in {400, 405, 413, 415, 422}:
        raise RequestRejected(f"{label} rejected the request. Check the provider setup.")
    if not 200 <= status < 300:
        raise OutcomeUnknown(f"{label} returned HTTP {status} without a usable acknowledgement.")
    try:
        result = response.json()
    except ValueError:
        result = None
    if not isinstance(result, dict) or "error" in result or result.get("object") == "error":
        raise OutcomeUnknown(f"{label} returned an unreadable acknowledgement.")
    return result


def _date_value(value):
    if not value:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value).isoformat()
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo:
            parsed = parsed.astimezone(timezone.utc)
        return parsed.isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def _posting(value):
    if not value:
        return None
    try:
        parts = urlsplit(value)
        if (
            parts.scheme not in {"http", "https"} or not parts.hostname
            or parts.username is not None or parts.password is not None
            or "\\" in parts.netloc or any(char.isspace() for char in value)
        ):
            return None
        query = parse_qsl(parts.query, keep_blank_values=True)
        public_params = [
            (key, item)
            for key, item in query
            if key.lower() in POSTING_QUERY_KEYS and re.fullmatch(r"[a-zA-Z0-9_.-]{1,120}", item)
        ]
        if parts.hostname in INDEED_HOSTS and parts.path.rstrip("/") == "/viewjob":
            job_keys = [item for key, item in query if key == "jk"]
            if len(job_keys) == 1 and re.fullmatch(r"[A-Fa-f0-9]{16}", job_keys[0]):
                public_params.append(("jk", job_keys[0]))
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(public_params), ""))
        return url if len(url) <= 2000 else None
    except ValueError:
        return None


def posting_match(value):
    """Compare the original URL so removing private query data can't conflate two jobs."""
    return canonical_job_url(value) if _posting(value) else ""


def notion_values(row, key):
    stage = str(row["outcome"] or "").title()
    if stage not in NOTION_STAGES:
        raise IntegrationError(f"Application {row['id']} has an unsupported stage.")
    return {
        "Role": str(row["role"] or "Untitled role")[:2000],
        "RoleTrail ID": key,
        "Company": str(row["company"] or "")[:2000],
        "Stage": stage,
        "Posting": _posting(row["job_url"]),
        "Applied": _date_value(row["applied_at"]),
        "Follow-up": _date_value(row["follow_up"]),
    }


def notion_properties(values):
    properties = {}
    for name, value in values.items():
        kind = NOTION_FIELDS[name]
        if kind in {"title", "rich_text"}:
            serialized = [{"type": "text", "text": {"content": value}}] if value else []
        elif kind == "select":
            serialized = {"name": value}
        elif kind == "date":
            serialized = {"start": value} if value else None
        else:
            serialized = value
        properties[name] = {kind: serialized}
    return properties


def notion_page_values(properties):
    values = {}
    try:
        for name, kind in NOTION_FIELDS.items():
            value = properties[name][kind]
            if kind in {"title", "rich_text"}:
                value = "".join(
                    part.get("plain_text", part.get("text", {}).get("content", "")) for part in value
                )
            elif kind == "select":
                value = (value or {}).get("name")
            elif kind == "date":
                # An owner-edited date range differs from the source's single date.
                value = value if (value or {}).get("end") else _date_value((value or {}).get("start"))
            values[name] = value
    except (KeyError, AttributeError, TypeError):
        raise IntegrationError("Notion returned incomplete tracker properties. Check the data source schema.") from None
    return values


class NotionClient:
    def __init__(self, settings, http):
        self.source = settings.source
        self.http = http
        self.headers = {
            "Authorization": f"Bearer {settings.token}",
            "Notion-Version": NOTION_VERSION,
        }
        self.next_request = 0.0

    def _call(self, method, path, *, data=None, params=None):
        # Notion documents an average limit of three requests per second.
        time.sleep(max(0, self.next_request - time.monotonic()))
        self.next_request = time.monotonic() + 0.35
        return provider_json(
            self.http, method, f"https://api.notion.com/v1{path}",
            label="Notion", headers=self.headers, data=data, params=params,
        )

    def check_schema(self):
        response = self._call("GET", f"/data_sources/{self.source}")
        try:
            properties = response["properties"]
            for name, kind in NOTION_FIELDS.items():
                if properties.get(name, {}).get("type") != kind:
                    raise IntegrationError(f"Notion needs a {kind} property named {name}.")
            options = {item["name"] for item in properties["Stage"]["select"]["options"]}
        except (KeyError, TypeError, AttributeError):
            raise IntegrationError("Notion did not return a usable tracker schema.") from None
        missing = [stage for stage in NOTION_STAGES if stage not in options]
        if missing:
            raise IntegrationError("Add the missing Notion Stage options: " + ", ".join(missing) + ".")

    def pages(self, prefix, *, include_other_ledgers=False):
        path = f"/data_sources/{self.source}/query"
        params = [("filter_properties", field) for field in NOTION_FIELDS]
        data = {
            "filter": {"or": [
                {"property": "RoleTrail ID", "rich_text": {"starts_with": prefix}},
                {"property": "RoleTrail ID", "rich_text": {"is_empty": True}},
            ]},
            "page_size": 100,
            "result_type": "page",
            "archive_status": "all",
        }
        # An alternate link may already belong to an earlier ledger in the same
        # private data source. Inspect only the mirror properties in that case.
        if include_other_ledgers:
            del data["filter"]
        pages, candidates, cursors = {}, {}, set()
        while True:
            response = self._call("POST", path, data=data, params=params)
            if (response.get("request_status") or {}).get("type") == "incomplete":
                raise IntegrationError("Notion returned an incomplete set of pages. Sync stopped.")
            if not isinstance(response.get("results"), list) or not isinstance(response.get("has_more"), bool):
                raise IntegrationError("Notion returned an incomplete page list. Sync stopped.")
            for item in response["results"]:
                page = self._page(item)
                key = page.values["RoleTrail ID"]
                if not key or (include_other_ledgers and not key.startswith(prefix)):
                    if canonical := posting_match(page.values["Posting"]):
                        candidates.setdefault(canonical, {})[page.id] = page
                    continue
                if not key.startswith(prefix) or key in pages:
                    raise IntegrationError("Check for duplicate or unexpected RoleTrail IDs in Notion.")
                pages[key] = page
            if not response["has_more"]:
                return pages, candidates
            cursor = response.get("next_cursor")
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise IntegrationError("Notion returned invalid pagination. Sync stopped.")
            cursors.add(cursor)
            data = {**data, "start_cursor": cursor}

    @staticmethod
    def _page(page):
        if not isinstance(page, dict) or page.get("object") != "page":
            raise IntegrationError("Notion returned an unexpected tracker entry. Sync stopped.")
        return NotionPage(
            _uuid(page.get("id")), bool(
                page.get("archived") or page.get("in_trash") or page.get("is_archived")
                or page.get("archive_status") == "archived"
            ),
            notion_page_values(page.get("properties")),
        )

    def get_page(self, page_id):
        params = [("filter_properties", field) for field in NOTION_FIELDS]
        response = self._call("GET", f"/pages/{page_id}", params=params)
        page = self._page(response)
        parent = response.get("parent") or {}
        if page.id != page_id or parent.get("data_source_id") != self.source:
            raise IntegrationError("A Notion page moved or changed identity. Check the configured data source.")
        return page

    def create(self, values):
        response = self._call(
            "POST", "/pages", data={
                "parent": {"type": "data_source_id", "data_source_id": self.source},
                "properties": notion_properties(values),
            },
        )
        return _uuid(response.get("id"))

    def update(self, page_id, values):
        self._call("PATCH", f"/pages/{page_id}", data={"properties": notion_properties(values)})


@dataclass(frozen=True)
class NotionPage:
    id: str
    archived: bool
    values: dict


def send_whatsapp(settings, parameters, http):
    result = provider_json(
        http, "POST",
        f"https://graph.facebook.com/{settings.graph_version}/{settings.phone_id}/messages",
        label="WhatsApp", headers={"Authorization": f"Bearer {settings.token}"},
        data={
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": settings.owner_number,
            "type": "template",
            "template": {
                "name": settings.template,
                "language": {"code": settings.language},
                "components": [{
                    "type": "body",
                    "parameters": [{"type": "text", "text": str(value)} for value in parameters],
                }],
            },
        },
    )
    try:
        message_id = result["messages"][0]["id"]
    except (KeyError, TypeError, IndexError):
        message_id = None
    if not isinstance(message_id, str) or not message_id:
        raise OutcomeUnknown("WhatsApp did not return a message ID.")
    return message_id
