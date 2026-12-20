"""The candidate queue only consumes local synthetic receipts and captures."""
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
import os

import pytest

from jobfinder import source_candidates as queue

NOW = 1_800_000_000
STAMP = datetime.fromtimestamp(NOW, timezone.utc).isoformat()
SEED = "https://www.acme.example/"
PAGE = "https://www.acme.example/careers"


def append(path, **row):
    with path.open("a", encoding="utf8") as stream:
        stream.write(json.dumps(row) + "\n")


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(queue.config, "hosted", lambda: False)
    monkeypatch.setattr(queue.watch, "root", lambda: tmp_path)
    monkeypatch.setattr(queue.watch, "inventory", lambda: {SEED: [("Acme", "organization_link", "")]})
    monkeypatch.setattr(queue.extra_registry, "load", lambda: [])
    monkeypatch.setattr(queue.board_registry, "load", lambda: {})
    monkeypatch.setattr(queue.crawl_pages, "_resolve", lambda *args: pytest.fail("Unexpected DNS"))
    (tmp_path / "live-pages").mkdir()
    return tmp_path


def capture(base, html, seed=SEED, source=PAGE, when=NOW, **step):
    filename = sha256(source.encode()).hexdigest() + ".html.gz"
    path = base / "live-pages" / filename
    path.write_bytes(gzip.compress(html.encode()))
    os.utime(path, (when, when))
    entry = {"url": source, "state": "Read", "file": filename, **step}
    append(base / "live.jsonl", seed=seed,
           checked_at=datetime.fromtimestamp(when, timezone.utc).isoformat(), trail=[entry])
    return filename


def test_scoped_links_proof_deduplication_and_exclusions(base, monkeypatch):
    monkeypatch.setattr(queue.board_registry, "load", lambda: {"lever": ["acme"]})
    (base / "decisions.json").write_text('{"greenhouse:incorrect":"mismatch"}', encoding="utf8")
    filename = capture(base, """
        <a href="/jobs/123">Developer</a>
        <a href="/jobs/123">Read more</a>
        <a href="https://jobs.lever.co/Acme/123">Known</a>
        <a href="https://job-boards.greenhouse.io/incorrect">Mismatch</a>
        <a href="https://jobs.ashbyhq.com/acme">Roles</a>
        <a href="https://jobs.ashbyhq.com/acme/different">Role</a>
        <iframe src="https://boards.greenhouse.io/embed/job_board?for=Acme"></iframe>
        <a href="https://www.acme.example/open-positions/">Careers</a>
        <a href="https://www.acme.example/news/jobs">News</a>
        <a href="https://www.acme.example/jobs?utm_source=test">Tracked</a>
        <a href="https://www.acme.example/jobs/one?token=x">Secret</a>
        <a href="https://jobs.other.example/jobs">Other employer</a>
        <a href="https://jobs.smartrecruiters.com/oneclick-ui">Generic</a>
        <a href="https://www.linkedin.com/jobs">Portal</a>
        <a href="https://acme.wd1.myworkdayjobs.com/en-US/External">Board</a>
        <a href="https://acme.zohorecruit.in/jobs/Careers">Public jobs</a>
        <a href="http://www.acme.example/jobs">HTTP</a>
    """)
    assert queue.refresh(now=NOW)["current"] == 6
    found = queue.due(now=NOW)
    assert {r["board_id"] for r in found if r["kind"] == "board"} == {
        "greenhouse:Acme", "ashby:acme", "workday:acme:wd1:External", "zoho-in:acme"}
    assert {r["url"] for r in found if r["kind"] == "page"} == {
        PAGE, "https://www.acme.example/open-positions/"}
    assert found[0]["url"] == PAGE and found[0]["individual_links"] == 1
    assert all(r["company"] == "Acme" and r["seed"] == SEED and r["source_url"] == PAGE
               and r["proof"] == {"method": "live", "file": filename} for r in found)
    assert not queue.due(now=NOW + 1)


@pytest.mark.parametrize("entries", [
    [("Acme", "portal", "")], [("Acme", "startup", "shared_link")],
    [("Acme", "careers_link", ""), ("Other", "startup", "")],
])
def test_held_or_shared_and_portal_seeds_are_excluded(base, monkeypatch, entries):
    monkeypatch.setattr(queue.watch, "inventory", lambda: {SEED: entries})
    capture(base, '<a href="/jobs">Jobs</a>')
    assert queue.refresh(now=NOW)["current"] == 0


@pytest.mark.parametrize("override", [{"file": "../other.html.gz"}, {"state": "HTTP 403"},
                                      {"source": "https://unrelated.example/jobs"},
                                      {"when": NOW - 86401}, {"when": NOW + 301}])
def test_untrusted_or_stale_captures(base, override):
    capture(base, '<a href="/jobs">Jobs</a>', **override)
    assert not queue.refresh(now=NOW)["current"]


def test_rendered_links_require_matching_watcher_and_input_evidence(base, monkeypatch):
    monkeypatch.setattr(queue.watch, "inventory", lambda: {PAGE: [("Acme", "careers_link", "")]})
    filename = capture(base, "<div>Jobs</div>", seed=PAGE)
    row = dict(company="Acme", url=PAGE, checked_at=STAMP)
    append(base / "crawl-results.jsonl", **row, seed=PAGE, file=filename, state="Read")
    append(base / "crawl-css.jsonl", **row, state="extracted",
           items=[{"href": "/jobs/123"}, {"href": "/careers"}, {"href": "/openings"}])
    append(base / "crawl-browser.jsonl", **row, state="extracted",
           items=[{"href": "https://jobs.lever.co/acmefresh"}])
    for mismatch in [{"company": "Other"}, {"checked_at": "wrong"}, {"url": SEED}]:
        append(base / "crawl-browser.jsonl", **{**row, **mismatch}, state="extracted",
               items=[{"href": "https://jobs.lever.co/untrusted"}])
    assert queue.refresh(now=NOW)["current"] == 2
    assert {r["proof"]["method"] for r in queue.due(now=NOW)} == {"crawl-css", "crawl-browser"}
    append(base / "live.jsonl", seed=PAGE, trail=[{"url": PAGE, "state": "Robots disallow"}],
           checked_at=STAMP)
    assert not queue.refresh(now=NOW)["current"]
    assert not queue.due(now=NOW + 3600)


def test_cross_employer_board_conflicts_and_rotation(base, monkeypatch):
    second = "https://second.example/"
    monkeypatch.setattr(queue.watch, "inventory", lambda: {
        SEED: [("Acme", "careers_link", "")], second: [("Second", "startup", "")]})
    html = '<a href="https://jobs.lever.co/shared">Open</a><a href="/jobs">Openings</a>'
    capture(base, html + '<a href="/vacancies">Vacancies</a>')
    capture(base, html, second, second)
    assert queue.refresh(now=NOW)["current"] == 3
    first = queue.due(2, now=NOW)
    assert {row["company"] for row in first} == {"Acme", "Second"}
    assert all(not row["board_id"] for row in first)
    assert len(queue.due(2, now=NOW)) == 1


def test_backoff_survives_refresh_and_caps_retries(base):
    capture(base, '<a href="/jobs">Jobs</a>')
    now = NOW
    for turn in range(4):
        queue.refresh(now=now)
        row, = queue.due(now=now)
        assert row["attempts"] == turn + 1
        assert not queue.due(now=now + 1)
        assert queue.record(row["id"], "retry", reason="token=private", now=now)
        now += 1800 * 2**turn
        assert not queue.due(now=now - 1)
    assert queue.refresh(now=now)["states"] == {"review": 1}
    assert not queue.due(now=now)
    assert "private" not in (base / "source-candidates.json").read_text(encoding="utf8")


@pytest.mark.parametrize("decision", ["held", "connected", "review", "empty"])
def test_expired_lease_and_durable_decisions(base, decision):
    capture(base, '<a href="/jobs">Jobs</a>')
    queue.refresh(now=NOW)
    first, = queue.due(now=NOW)
    assert not queue.due(now=NOW + 899)
    second, = queue.due(now=NOW + 900)
    assert first["id"] == second["id"]
    assert queue.record(second["id"], decision, now=NOW + 900)
    assert not queue.record(second["id"], "retry", now=NOW + 900)
    assert not queue.due(now=NOW + 90000)
    capture(base, '<a href="/jobs">Jobs</a>', when=NOW + 90000)
    queue.refresh(now=NOW + 90000)
    assert bool(queue.due(now=NOW + 90000)) == (decision == "empty")


def test_employer_round_robin_across_small_claims(base, monkeypatch):
    second = "https://second.example/"
    monkeypatch.setattr(queue.watch, "inventory", lambda: {
        SEED: [("Acme", "organization_link", "")], second: [("Second", "startup", "")]})
    capture(base, '<a href="/jobs/123">Role</a><a href="https://jobs.lever.co/acme">Board</a>')
    capture(base, '<a href="/jobs">Jobs</a>', second, second)
    queue.refresh(now=NOW)
    first, = queue.due(1, now=NOW)
    assert first["company"] == "Acme" and first["individual_links"] == 1
    assert queue.record(first["id"], "review", now=NOW)
    other, = queue.due(1, now=NOW + 1)
    assert other["company"] == "Second"


def test_no_lingering_links_when_capture_is_deleted(base):
    filename = capture(base, "", links=["/careers/jobs"])
    assert queue.refresh(now=NOW)["current"] == 1
    (base / "live-pages" / filename).unlink()
    assert queue.refresh(now=NOW)["current"] == 0
    assert not queue.due(now=NOW)


def test_known_boards_and_secondary_navigation_are_ignored(base, monkeypatch):
    monkeypatch.setattr(queue.workday, "SEEDS", [("acme", "wd1", "External")])
    capture(base, """
        <a href="https://acme.wd1.myworkdayjobs.com/en-US/External">Already registered</a>
        <a href="/careers/benefits">Benefits</a>
        <a href="/community/jobs">Other employers</a>
        <a href="/jobs/2345/details">Individual role</a>
        <a href="/careers/jobs">Jobs</a>
        <a href="https://careers.acme.example/">Openings</a>
    """, source=SEED)
    assert queue.refresh(now=NOW)["current"] == 2
    assert {row["url"] for row in queue.due(now=NOW)} == {
        "https://careers.acme.example/", PAGE + "/jobs"}


def test_abandoned_verifications_have_a_retry_limit(base):
    capture(base, '<a href="/jobs">Jobs</a>')
    queue.refresh(now=NOW)
    for attempt in range(4):
        row, = queue.due(now=NOW + attempt * 900)
        assert row["attempts"] == attempt + 1
    assert not queue.due(now=NOW + 4 * 900)
    assert queue.refresh(now=NOW + 4 * 900)["states"] == {"review": 1}


def test_board_hint_prioritizes_html_but_cannot_create_a_claim(base, monkeypatch):
    monkeypatch.setattr(queue, "_HTML_BATCH", 3)
    seeds = {f"https://{name}.example/": [(name, "startup", "")]
             for name in ["one", "two", "three", "four", "zebra"]}
    monkeypatch.setattr(queue.watch, "inventory", lambda: seeds)
    for seed in seeds:
        if "zebra" in seed:
            capture(base, '<a href="https://jobs.lever.co/zebra">Jobs</a>', seed, seed,
                    boards={"ashby:injected": "embedded"})
        else:
            capture(base, '<a href="/careers">Careers</a>', seed, seed)
    assert queue.refresh(now=NOW)["current"] == 3
    first = queue.due(now=NOW)
    assert [row["board_id"] for row in first if row["board_id"]] == ["lever:zebra"]
    assert queue.refresh(now=NOW + 3600)["current"] == 3
    second = queue.due(now=NOW + 3600)
    assert len({row["company"] for row in first + second}) == len(seeds)
