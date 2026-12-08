"""Synthetic exports only. No test talks to an inbox, portal or SMTP host."""

from email.message import EmailMessage
import sqlite3

import pytest

from jobfinder import mail_import as mail, store, tracker

LI = "https://www.linkedin.com/jobs/view/1234567890/"
NK = "https://www.naukri.com/job-listings-software-engineer-bengaluru-021226000123"
GH = "https://job-boards.greenhouse.io/example/jobs/8321"


def eml(text, *, html=False, ident="<alert@sample.invalid>"):
    msg = EmailMessage()
    msg["From"] = "Private Person <private-person@example.invalid>"
    msg["To"] = "personal-address@example.invalid"
    msg["Subject"] = "Sensitive random secret phrase"
    msg["Date"] = "Tue, 8 Dec 2026 09:30:00 +0530"
    if ident:
        msg["Message-ID"] = ident
    msg.set_content(text, subtype="html" if html else "plain")
    return msg


def test_direct_paths_are_canonical_and_untrusted_query_is_never_kept():
    raw = eml(
        "See https://www.linkedin.com/comm/jobs/view/engineer-at-example-1234567890/?trackingId=private\n"
        f"Also {NK}?utm_source=alice&unlisted=private#private\n"
        "https://boards.greenhouse.io/example/jobs/8321?gh_src=private\n"
        "https://www.linkedin.com/jobs/view/1234567890/?another=param."
    ).as_bytes()
    assert mail.inspect_message(raw).links == (("LinkedIn", LI), ("Naukri", NK), ("Greenhouse", GH))


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com.evil.invalid/jobs/view/1234567890/",
        "https://www.linkedin.com@evil.invalid/jobs/view/1234567890/",
        "https://owner:secret@www.linkedin.com/jobs/view/1234567890/",
        "https://www.linkedin.com:444/jobs/view/1234567890/",
        "https://www.linkedin.com/safety/go?url=https%3A%2F%2Fexample.test",
        "https://www.naukri.com/login",
        "http://www.linkedin.com/jobs/view/1234567890/",
        "https://example.test/jobs/123",
        "https://jobs.lever.co/x/private-token",
        "https://www.naukri.com/job-listings-private%40example.com-021226000123",
    ],
)
def test_wrapper_profile_nonposting_external_and_credentials_are_skipped(url):
    assert mail.posting_url(url) is None


def test_approved_vendor_routes_preserve_id_and_drop_query():
    jid = "86b58ca0-ff3a-4ecf-afb8-94c461f4fc97"
    for name, uri in [
        ("Lever", f"https://jobs.eu.lever.co/tenant/{jid}"),
        ("Ashby", f"https://jobs.ashbyhq.com/org/{jid}"),
        ("Workday", "https://tenant.wd1.myworkdayjobs.com/en-US/External/job/India/Engineer_R1234"),
        ("Amazon Jobs", "https://www.amazon.jobs/en/jobs/123456/engineer"),
    ]:
        assert mail.posting_url(uri + "?token=secret#ref") == (name, uri)


def test_only_visible_labelled_html_links_reach_research():
    msg = eml(
        f"""<html><head>{NK}</head><body><a href="{LI}?token=abc"><b>View role</b></a>
        <a href="{GH}"><img src="https://example.test/pixel"></a><div hidden><a href="{NK}">Hidden</a></div>
        <p aria-hidden="true">{GH}</p><span style="display: none"><a href="{NK}">Hidden</a></span>
        <script>{NK}</script><a href="https://tracker.invalid/re/?user=secret">{NK}</a></body></html>""",
        html=True,
    )
    assert mail.inspect_message(msg.as_bytes()).links == (("LinkedIn", LI),)


def test_ignores_nested_message_and_text_attachments():
    msg = eml("This mail has no posting.")
    msg.add_attachment(GH, filename="personal.txt")
    msg.add_attachment(eml(NK))
    assert mail.inspect_message(msg.as_bytes()).links == ()


def test_dry_run_does_not_create_a_database_or_print_personal_headers(tmp_path, capsys):
    p, db = tmp_path / "sample.eml", tmp_path / "no-write.db"
    p.write_bytes(eml(LI + "?trk=secret").as_bytes())
    assert mail.main([str(p), "--db", str(db), "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert LI in text and not db.exists()
    assert all(x not in text for x in ("private-person", "secret", "sensitive", "personal-address"))


@pytest.mark.parametrize("ident", [None, "<abc@example.invalid>"])
def test_idempotent_import_without_storing_mail_or_the_sender(tmp_path, ident):
    db = tmp_path / "db"
    m = eml(LI + "?trk=tracking-secret", ident=ident)
    x = mail.inspect_message(m.as_bytes())
    with tracker.session(write=True, db_path=db) as conn:
        assert mail.save(conn, x)["signals_added"] == 1
        if ident:
            m["X-Delivery-Route"] = "a different export of this mail"
            assert mail.inspect_message(m.as_bytes()).content_sha != x.content_sha
        assert mail.save(conn, mail.inspect_message(m.as_bytes()))["status"] == "already imported"
        assert conn.execute("SELECT COUNT(*) FROM mail_imports").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0
        assert conn.execute("SELECT url FROM research_signals").fetchone()[0] == LI
    payload = db.read_bytes()
    for sensitive in [
        "Private Person",
        "private-person@",
        "personal-address@",
        "Sensitive random secret phrase",
        "abc@example.invalid",
        "tracking-secret",
    ]:
        assert sensitive.encode() not in payload


def test_recruiter_event_requires_explicit_link_never_marks_application_or_reply(tmp_path):
    db = tmp_path / "db"
    x = mail.inspect_message(
        eml("Thank you for applying to Company. Your application is accepted.").as_bytes()
    )
    with tracker.session(write=True, db_path=db) as conn:
        first = store.record_application(conn, company="Company", role="Engineer")
        second = store.record_application(conn, company="Company", role="Engineer")
        assert mail.save(conn, x)["status"].startswith("skipped")
        assert mail.save(conn, x, first, "recruiter")["linked"] is True
        assert mail.save(conn, x, first, "recruiter")["linked"] is False
        with pytest.raises(mail.ImportProblem, match="different application"):
            mail.save(conn, x, second, "recruiter")
        with pytest.raises(mail.ImportProblem, match="does not exist"):
            mail.save(conn, x, 999, "recruiter")
        [event] = tracker.history(conn, first)
        assert event["event"] == "Recruiter follow-up linked"
        assert "2026-12-08T04:00:00+00:00" in event["detail"]
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM applications WHERE outcome!='prepared' "
                "OR first_response_at IS NOT NULL OR applied_at IS NOT NULL"
            ).fetchone()[0]
            == 0
        )


def test_existing_research_import_can_be_linked_later(tmp_path):
    x = mail.inspect_message(eml(GH).as_bytes())
    with tracker.session(write=True, db_path=tmp_path / "db") as conn:
        app = store.record_application(conn, company="Company", role="Engineer")
        assert mail.save(conn, x)["signals_added"] == 1
        result = mail.save(conn, x, app, "alert")
        assert result["signals_added"] == 0 and result["linked"]
        assert len(tracker.history(conn, app)) == 1


def test_hard_limits_for_file_batch_mime_body_and_unique_links(tmp_path):
    with pytest.raises(mail.ImportProblem, match="2 MB"):
        mail.inspect_message(b"x" * (mail.MAX_BYTES + 1))
    with pytest.raises(mail.ImportProblem, match="boundaries"):
        mail.inspect_message(b"From: test\n" + b"\n--a" * 251)
    with pytest.raises(mail.ImportProblem, match="500 KB"):
        mail.inspect_message(b"Subject: a\n\n" + b"x" * 500001)
    with pytest.raises(mail.ImportProblem, match="posting links"):
        mail.inspect_message(
            eml(
                "\n".join(f"https://www.linkedin.com/jobs/view/{100000 + i}/" for i in range(101))
            ).as_bytes()
        )
    p = tmp_path / "sample.eml"
    p.write_bytes(eml(GH).as_bytes())
    assert mail.main([str(p)] * 21) == 1
    assert mail.main(["--application-id", "1", str(p), str(p)]) == 1


def test_cli_save_is_atomic_on_batch_parse_failure(tmp_path):
    good, bad, db = (tmp_path / x for x in ["a.eml", "b.eml", "db"])
    good.write_bytes(eml(GH).as_bytes())
    bad.write_bytes(b"this is not an email")
    assert mail.main(["--save", "--db", str(db), str(good), str(bad)]) == 1
    assert not db.exists()
    assert mail.main(["--save", "--db", str(db), str(good)]) == 0
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT COUNT(*) FROM research_signals").fetchone()[0] == 1
