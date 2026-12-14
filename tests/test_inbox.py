"""Fixture-only intake checks. Mock external connections and use synthetic identities."""

import base64
import json
from email.message import EmailMessage

import pytest

from jobfinder import inbox, mail_import, store
from jobfinder import inbox_calendar as calendar
from jobfinder import inbox_sources as sources

INDEED = "https://www.indeed.com/viewjob?jk=0123456789abcdef"
IG = "https://www.instagram.com/p/ABCDEF1234/"
ACCESS = "fake-access-token"
CALENDAR_FILE = """BEGIN:VCALENDAR
VERSION:2.0
METHOD:REQUEST
BEGIN:VEVENT
UID:private-uid@example.invalid
STATUS:CONFIRMED
SUMMARY:Interview at Private Company
DTSTART;TZID=Asia/Kolkata:20301208T150000
DTEND;TZID=Asia/Kolkata:20301208T153000
ORGANIZER:mailto:organizer@example.invalid
ATTENDEE:mailto:applicant@example.invalid
DESCRIPTION:link to a private meeting
LOCATION:private address
END:VEVENT
END:VCALENDAR
"""


def credential(monkeypatch, tmp_path, variable):
    path = tmp_path / f"{variable}.json"
    path.write_text(json.dumps({
        "client_id": "fake-client.apps.googleusercontent.com",
        "client_secret": "fake-client-secret", "refresh_token": "fake-refresh-token",
    }))
    path.chmod(0o600)
    monkeypatch.setenv(variable, str(path))
    return path


def oauth_response(scope):
    return {"scope": scope, "access_token": ACCESS, "token_type": "Bearer"}


def invitation(calendar_text=CALENDAR_FILE):
    msg = EmailMessage()
    msg["From"] = "sender@example.invalid"
    msg["To"] = "recipient@example.invalid"
    msg["Message-ID"] = "<intake@example.invalid>"
    msg["Subject"] = "Private invitation"
    msg.set_content(INDEED + "&trk=secret-identifier")
    msg.add_attachment(calendar_text, subtype="calendar", filename="confidential.ics")
    return msg.as_bytes()


def test_gmail_preview_and_atomic_dedup_save(monkeypatch, tmp_path, capsys):
    credential(monkeypatch, tmp_path, "JOBFINDER_GMAIL_OAUTH_FILE")
    db = tmp_path / "private.db"
    calls = []

    def http(provider, method, url, **kwargs):
        calls.append((method, url))
        if provider == "Google OAuth":
            assert kwargs["data"]["scope"] == sources.GMAIL_SCOPE
            return oauth_response(sources.GMAIL_SCOPE)
        assert provider == "Gmail" and kwargs["headers"]["Authorization"] == f"Bearer {ACCESS}"
        if url.endswith("/labels"):
            return {"labels": [
                {"type": "system", "name": "Job Finder", "id": "INBOX"},
                {"type": "user", "name": "Job Finder", "id": "Label_31"},
            ]}
        if url.endswith("/messages"):
            assert kwargs["params"]["labelIds"] == "Label_31"
            assert kwargs["params"]["includeSpamTrash"] == "false"
            return {"messages": [{"id": "fixture_msg"}], "nextPageToken": "private-page"}
        assert url.endswith("/messages/fixture_msg") and kwargs["params"]["format"] == "raw"
        raw = base64.urlsafe_b64encode(invitation()).decode().rstrip("=")
        return {"raw": raw, "labelIds": ["Label_31"]}

    args = ["gmail", "--label", "Job Finder", "--db", str(db)]
    assert inbox.main(args, http=http) == 0
    output = capsys.readouterr().out
    assert INDEED in output and "2030-12-08T09:30:00+00:00" in output
    assert "first page" in output and not db.exists()
    assert all(value not in output for value in ("example.invalid", "private-page", "secret-identifier"))
    assert inbox.main([*args, "--save"], http=http) == 0
    assert inbox.main([*args, "--save"], http=http) == 0
    with store.session(db) as conn:
        assert [r["url"] for r in conn.execute("SELECT url FROM research_signals")] == [INDEED]
        assert conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM mail_imports").fetchone()[0] == 1
    assert all(value not in db.read_bytes() for value in (
        b"example.invalid", b"private-page", b"secret-identifier", b"fixture_msg", b"Private invitation",
    ))
    assert {method for method, url in calls if url.startswith(sources.GMAIL)} == {"GET"}


def test_gmail_aborts_before_read_with_overbroad_oauth(monkeypatch, tmp_path, capsys):
    credential(monkeypatch, tmp_path, "JOBFINDER_GMAIL_OAUTH_FILE")

    def http(provider, method, url, **kwargs):
        assert provider == "Google OAuth"
        return oauth_response(sources.GMAIL_SCOPE + " https://mail.google.com/")

    assert inbox.main(["gmail", "--label", "Job Finder"], http=http) == 1
    assert "expected scope" in capsys.readouterr().err


def test_gmail_unexpected_id_never_reaches_transport():
    calls = []

    def http(provider, method, url, **kwargs):
        calls.append(url)
        if url.endswith("/labels"):
            return {"labels": [{"type": "user", "name": "Job Finder", "id": "Label_31"}]}
        return {"messages": [{"id": "https://127.0.0.1/secret"}]}

    with pytest.raises(calendar.InboxProblem, match="invalid message identifier"):
        sources.gmail_messages(http, "Job Finder", 5, ACCESS)
    assert calls == [sources.GMAIL + "/labels", sources.GMAIL + "/messages"]


def test_transport_rejects_redirects_without_logging_the_target(monkeypatch, capsys, offline_x_search):
    class Redirect:
        status_code = 302

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def request(self, method, url, **kwargs):
            assert self.trust_env is False and kwargs["allow_redirects"] is False
            assert method == "GET" and url == sources.X_SEARCH
            return self

    monkeypatch.setattr(sources.requests, "Session", Redirect)
    monkeypatch.setenv("JOBFINDER_X_BEARER_TOKEN", ACCESS)
    assert inbox.main(["x", "--query", "private search"]) == 1
    error = capsys.readouterr().err
    assert "HTTP 302" in error and ACCESS not in error and "private search" not in error


@pytest.mark.parametrize("bad", [
    CALENDAR_FILE.replace("STATUS:CONFIRMED", "STATUS:TENTATIVE"),
    CALENDAR_FILE.replace("SUMMARY:Interview", "SUMMARY:Coffee"),
    CALENDAR_FILE.replace("DTEND;TZID=Asia/Kolkata:20301208T153000", ""),
    CALENDAR_FILE.replace("DTEND;TZID=Asia/Kolkata:20301208T153000", "DTEND;VALUE=DATE:20301208"),
    CALENDAR_FILE.replace(";TZID=Asia/Kolkata", ""),
    CALENDAR_FILE.replace("END:VEVENT", "RRULE:FREQ=DAILY\nEND:VEVENT"),
    CALENDAR_FILE.replace("Asia/Kolkata", "../Asia/Kolkata"),
    CALENDAR_FILE.replace("Asia/Kolkata", "America/New_York").replace("20301208T15", "20301103T01"),
    CALENDAR_FILE.replace("Asia/Kolkata", "America/New_York").replace("20301208T15", "20300310T02"),
])
def test_calendar_rejects_dates_that_would_require_guessing(bad):
    assert calendar.resolve(calendar.parse_calendar(bad.encode())) == ()


def test_calendar_suppresses_visible_cancellation_and_conflicting_revisions():
    original = calendar.parse_calendar(CALENDAR_FILE.encode())
    cancelled = CALENDAR_FILE.replace("METHOD:REQUEST", "METHOD:CANCEL").replace("BEGIN:VEVENT", "BEGIN:VEVENT\nSEQUENCE:1")
    conflict = CALENDAR_FILE.replace("T153000", "T160000")
    assert len(calendar.resolve(original)) == 1
    assert calendar.resolve(original + calendar.parse_calendar(cancelled.encode())) == ()
    assert calendar.resolve(original + calendar.parse_calendar(conflict.encode())) == ()
    assert calendar.resolve(calendar.parse_calendar(CALENDAR_FILE.encode(), "CANCEL")) == ()


@pytest.mark.parametrize(("original_line", "revision_line"), [
    ("DTSTART;TZID=Asia/Kolkata:20301208T150000\n", "DTSTART;TZID=India Standard Time:20301209T150000\n"),
    ("STATUS:CONFIRMED\n", ""),
    ("SUMMARY:Interview at Private Company\n", "SUMMARY:Coffee\n"),
    ("DTEND;TZID=Asia/Kolkata:20301208T153000\n", ""),
    ("END:VEVENT\n", "RECURRENCE-ID:20301208T093000Z\nEND:VEVENT\n"),
    ("END:VEVENT\n", "RRULE:FREQ=WEEKLY\nEND:VEVENT\n"),
    ("END:VEVENT\n", "DTSTART:20301212T120000Z\nEND:VEVENT\n"),
    ("METHOD:REQUEST\n", "METHOD:ADD\n"),
])
def test_unavailable_newer_calendar_revision_suppresses_only_that_uid(original_line, revision_line):
    original = CALENDAR_FILE.replace("BEGIN:VEVENT\n", "BEGIN:VEVENT\nSEQUENCE:1\n")
    newer = original.replace("SEQUENCE:1", "SEQUENCE:2").replace(original_line, revision_line)
    (unknown,) = calendar.parse_calendar(newer.encode())
    assert unknown.sequence == 2 and unknown.interview is None

    (older,) = calendar.parse_calendar(original.encode())
    (unrelated,) = calendar.parse_calendar(original.replace("private-uid@", "unrelated@").encode())
    (restored,) = calendar.parse_calendar(original.replace("SEQUENCE:1", "SEQUENCE:3").encode())
    assert calendar.resolve((older, unknown, unrelated)) == (unrelated.interview,)
    assert calendar.resolve((unknown, older)) == ()
    assert calendar.resolve((unknown, restored)) == (older.interview,)


def test_calendar_accepts_explicit_date_time_value_parameter():
    body = CALENDAR_FILE.replace(";TZID", ";VALUE=DATE-TIME;TZID").replace("CONFIRMED", "confirmed")
    assert calendar.resolve(calendar.parse_calendar(body.encode())) == calendar.resolve(
        calendar.parse_calendar(CALENDAR_FILE.encode())
    )


def test_file_preview_export_and_no_overwrite(tmp_path, capsys):
    eml = tmp_path / "fixture.eml"
    eml.write_bytes(invitation())
    result = tmp_path / "safe.ics"
    [item] = calendar.resolve(calendar.from_message(eml.read_bytes()))
    args = ["interview", str(eml)]
    assert inbox.main(args) == 0
    assert item.selection in capsys.readouterr().out
    assert inbox.main([*args, "--select", item.selection, "--export", str(result)]) == 0
    saved = result.read_bytes()
    assert b"SUMMARY:Interview\r\n" in saved and b"DTSTART:20301208T093000Z\r\n" in saved
    assert all(secret not in saved for secret in (
        b"example.invalid", b"Private Company", b"LOCATION", b"DESCRIPTION", b"ATTENDEE", b"ORGANIZER",
    ))
    assert calendar.resolve(calendar.parse_calendar(saved)) == (item,)
    assert inbox.main([*args, "--select", item.selection, "--export", str(result)]) == 1
    assert result.read_bytes() == saved


def test_selected_calendar_import_only_sends_private_copy(monkeypatch, tmp_path):
    credential(monkeypatch, tmp_path, "JOBFINDER_CALENDAR_OAUTH_FILE")
    path = tmp_path / "fixture.ics"
    path.write_text(CALENDAR_FILE)
    [item] = calendar.resolve(calendar.parse_calendar(path.read_bytes()))
    writes = []

    def http(provider, method, url, **kwargs):
        if provider == "Google OAuth":
            assert kwargs["data"]["scope"] == calendar.CALENDAR_SCOPE
            return oauth_response(calendar.CALENDAR_SCOPE)
        assert provider == "Google Calendar"
        assert url.startswith(calendar.CALENDAR_EVENTS)
        if method == "GET":
            assert kwargs["params"]["iCalUID"] == item.uid
            return {"items": writes}
        assert method == "POST" and url.endswith("/import")
        payload = kwargs["json"]
        assert set(payload) == {"iCalUID", "summary", "visibility", "start", "end", "reminders"}
        assert payload["summary"] == "Interview" and payload["visibility"] == "private"
        assert payload["start"]["dateTime"] == "2030-12-08T09:30:00+00:00"
        writes.append(payload)
        return {}

    assert inbox.main(["interview", str(path), "--select", "stale", "--calendar"], http=http) == 1
    command = ["interview", str(path), "--select", item.selection, "--calendar"]
    assert inbox.main(command, http=http) == 0
    assert inbox.main(command, http=http) == 0
    assert len(writes) == 1


@pytest.mark.parametrize("untrusted", [
    "http://www.indeed.com/viewjob?jk=0123456789abcdef",
    "https://www.indeed.com/viewjob?jk=0123456789abcdef&jk=1111111111111111",
    "https://www.indeed.com/rc/clk?jk=0123456789abcdef",
    "https://share.indeed.com/viewjob?jk=0123456789abcdef",
    "https://x.com@127.0.0.1/person/status/123",
    "https://x.com:8000/person/status/123",
    "https://instagram.com.evil.invalid/p/ABCDEF1234/",
    "https://t.me/+private",
    "https://chat.whatsapp.com/private",
    "https://www.linkedin.com/in/private-name",
])
def test_only_stable_public_routes_are_admitted(untrusted):
    assert sources.public_link(untrusted) is None


def test_link_canonicalization_discards_sharing_identifiers():
    assert mail_import.posting_url("https://in.indeed.com/viewjob?jk=0123456789ABCDEF&from=mail") == ("Indeed", INDEED)
    for raw, expected in [
        (IG + "?igsh=secret#fragment", IG),
        ("https://twitter.com/example/status/1234?s=19", "https://x.com/i/web/status/1234"),
        ("https://www.linkedin.com/posts/name_activity-1234567890123-xyz?trk=secret",
         "https://www.linkedin.com/feed/update/urn:li:activity:1234567890123/"),
        ("https://t.me/s/example_channel/12?secret=x", "https://t.me/example_channel/12"),
    ]:
        assert sources.public_link(raw).url == expected


def test_telegram_owner_only_pasted_and_forwarded_links(monkeypatch):
    monkeypatch.setenv("JOBFINDER_TELEGRAM_INTAKE_TOKEN", "12345:fake-fixture-token")
    monkeypatch.setenv("JOBFINDER_TELEGRAM_OWNER_ID", "1111")
    owner = {"id": 1111, "is_bot": False}
    chat = {"id": 1111, "type": "private"}

    def http(provider, method, url, **kwargs):
        assert provider == "Telegram" and method == "GET" and url.endswith("/getUpdates")
        assert "offset" not in kwargs["params"]
        return {"ok": True, "result": [
            {"message": {"from": owner, "chat": chat, "text": INDEED,
                         "entities": [{"type": "text_link", "url": IG + "?igsh=secret"}]}},
            {"message": {"from": owner, "chat": chat, "forward_origin": {
                "type": "channel", "chat": {"type": "channel", "username": "sample_channel"}, "message_id": 1,
            }}},
            {"message": {"from": {"id": 2222, "is_bot": False}, "chat": chat,
                         "text": "https://x.com/someone/status/123"}},
            {"message": {"from": owner, "chat": {"id": 1111, "type": "group"},
                         "text": "https://x.com/someone/status/456"}},
        ]}

    assert [signal.url for signal in sources.telegram_signals(http, 10)] == [
        INDEED, IG, "https://t.me/sample_channel/1",
    ]


def test_x_and_instagram_use_only_official_api_hosts(monkeypatch, offline_x_search):
    monkeypatch.setenv("JOBFINDER_X_BEARER_TOKEN", ACCESS)
    monkeypatch.setenv("JOBFINDER_INSTAGRAM_ACCESS_TOKEN", ACCESS)
    monkeypatch.setenv("JOBFINDER_INSTAGRAM_USER_ID", "123456")

    def http(provider, method, url, **kwargs):
        assert method == "GET" and kwargs["headers"]["Authorization"] == f"Bearer {ACCESS}"
        if provider == "X API":
            assert url == sources.X_SEARCH
            return {"data": [{"id": "123", "text": "private fixture text",
                              "entities": {"urls": [{"expanded_url": INDEED}]}}]}
        if url.endswith("/ig_hashtag_search"):
            assert kwargs["params"]["q"] == "engineers"
            return {"data": [{"id": "4444"}]}
        assert url == sources.INSTAGRAM_GRAPH + "/4444/recent_media"
        assert kwargs["params"]["fields"] == "permalink"
        return {"data": [{"permalink": IG}, {"permalink": INDEED}],
                "paging": {"next": "https://127.0.0.1/private"}}

    assert [signal.url for signal in sources.x_signals(http, "engineer", 10)] == [
        "https://x.com/i/web/status/123", INDEED,
    ]
    assert [signal.url for signal in sources.instagram_signals(http, "#engineers", 10)] == [IG]
