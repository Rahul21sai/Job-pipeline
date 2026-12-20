"""Offline Crawl4AI integration and fallback behavior."""
from datetime import datetime, timedelta, timezone
import gzip

import pytest

from jobfinder import crawl_worker as worker, rendered_sources as crawl, source_watch


def _row():
    return dict(company="Example", url="https://example.org/careers", cohort="pilot",
                checked_at=datetime.now(timezone.utc).isoformat(), file="test", state="Read")


def test_capture_is_bound_to_url_and_last_check(tmp_path):
    row = _row()
    file = crawl._capture(tmp_path, row["url"])
    file.parent.mkdir()
    file.write_bytes(gzip.compress(b"<h1>Welcome</h1>"))
    row["file"] = file.name
    row["checked_at"] = datetime.fromtimestamp(file.stat().st_mtime, timezone.utc).isoformat()
    assert worker._load(tmp_path, row) == "<h1>Welcome</h1>"
    with pytest.raises(ValueError):
        worker._load(tmp_path, dict(row, file="../outside.html.gz"))
    with pytest.raises(ValueError):
        worker._load(tmp_path, dict(row, checked_at="2000-01-01T00:00:00Z"))


def test_ownership_and_duplicate_handoffs(tmp_path, monkeypatch):
    row = _row()
    seed = row["url"]
    labels = {seed: [("Example", "careers_link", "")]}
    watch = {seed: dict(trail=[dict(url=seed, state="Read")])}
    monkeypatch.setattr(source_watch, "additional_sites", lambda: [("Example", seed, "careers_link")])
    def collect():
        return crawl._rows(tmp_path, {"Example": seed}, labels, watch, first_only=True)
    assert len(collect()) == 1 and collect()[0]["state"] == "Read"
    labels[seed].append(("Example Tools", "careers_link", "shared_link"))
    assert collect()[0]["state"].startswith("Review")
    assert crawl._pilot(tmp_path) == {}


def test_crawl_merge_requires_individual_role_and_matching_receipt(tmp_path):
    row = _row()
    hit = dict(href="/jobs/112233", title="Software Engineer I")
    output = dict(row, state="extracted", items=[
        hit, dict(hit, href="javascript:alert(1)"), dict(hit, href="https://other.test/jobs/111"),
        dict(hit, href="/careers"), dict(hit, title="Join the talent pool")])
    crawl._write_lines(tmp_path / "crawl-css.jsonl", [output])
    crawl._write_lines(tmp_path / "crawl-browser.jsonl", [
        dict(output, company="Impostor"), dict(output, checked_at="2000-01-01"),
        dict(output, items=[hit, dict(hit, href="/jobs/444555")])])
    report = crawl.merge([row], tmp_path)
    assert report["leads"] == 2 and report["employers"] == 1
    jobs = list(crawl._lines(tmp_path / "rendered-leads.jsonl"))
    assert {j["method"] for j in jobs} == {"css", "browser"}
    assert all(j["company"] == "Example" and j["source_url"] == row["url"] for j in jobs)
    crawl._write_lines(tmp_path / "crawl-css.jsonl", [dict(output, state="TimeoutError")])
    with pytest.raises(RuntimeError):
        crawl.merge([row], tmp_path, browser=False)
    assert list(crawl._lines(tmp_path / "rendered-leads.jsonl")) == jobs


def test_render_one_page_per_uncovered_pilot():
    pilot = _row()
    rows = [pilot, dict(pilot, url="https://example.org/jobs"), dict(pilot, company="Already found"),
            dict(pilot, company="No capture", file=None)]
    crawl._select(rows, [{"company": "Already found"}] * 2)
    assert [i for i in rows if i.get("render")] == [rows[1]]
    fresh = [_row(), dict(_row(), url="https://example.org/jobs")]
    crawl._select(fresh, [{"company": "Example"}], rows)
    assert [i for i in fresh if i.get("render")] == [fresh[0]]


def test_dns_retry_is_bounded_and_access_denials_stay_closed():
    def old(state, minutes=75):
        return dict(trail=[dict(state=state)],
                    checked_at=(datetime.now(timezone.utc)-timedelta(minutes=minutes)).isoformat())
    assert source_watch._cooldown(old("Must resolve to public addresses", 20))
    assert not source_watch._cooldown(old("Must resolve to public addresses"))
    assert source_watch._cooldown(old("Robots disallow this page."))
    assert source_watch._cooldown(old("Unexpected HTTP status 403."))


@pytest.mark.parametrize("error", [TimeoutError(), crawl._WorkerExit(63)])
@pytest.mark.parametrize("checkpoint", [False, True])
def test_css_deadline_publishes_only_current_work_and_retries(tmp_path, monkeypatch, error, checkpoint):
    monkeypatch.setattr(crawl.config, "ROOT", tmp_path)
    monkeypatch.setattr(crawl.config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(crawl.config, "hosted", lambda: False)
    monkeypatch.setattr(source_watch, "root", lambda: tmp_path)
    (tmp_path / "crawl-enabled").touch()
    row = _row()
    rows = [row, dict(row, url="https://example.org/jobs")]
    monkeypatch.setattr(crawl, "prepare", lambda: rows)

    def slow(mode, stop):
        assert mode == "css"
        item = dict(title="Software Engineer", href="/jobs/112233")
        output = dict(row, items=[item], state="extracted")
        if not checkpoint:
            output["checked_at"] = "2000-01-01"
        crawl._write_lines(tmp_path / "crawl-css.jsonl", [output])
        raise error

    monkeypatch.setattr(crawl, "_worker", slow)
    crawl.refresh()
    status = source_watch._read(tmp_path / "crawl-status.json")
    assert status["error"] == "TimeoutError" and status["retry_after"] > crawl.time.time()
    if checkpoint:
        assert status["state"] == "partial" and status["css_incomplete"] == 1
        assert status["css"] == status["leads"] == 1
    else:
        assert status["state"] == "failed"
        assert not (tmp_path / "rendered-leads.jsonl").exists()


def test_budget_expiry_preserves_current_cached_rows(tmp_path, monkeypatch):
    import asyncio
    row = _row()
    rows = [dict(row, url="https://example.org/jobs"), row]
    crawl._write_lines(tmp_path / "crawl-input.jsonl", rows)
    cached = dict(row, state="extracted", items=[])
    crawl._write_lines(tmp_path / "crawl-css.jsonl", [cached])
    monkeypatch.setattr(worker, "_load", lambda *a: "<main/>")
    with pytest.raises(TimeoutError):
        asyncio.run(worker.run(tmp_path, None, deadline=0))
    assert list(crawl._lines(tmp_path / "crawl-css.jsonl")) == [cached]


def test_worker_attempt_cannot_overwrite_published_results(tmp_path, monkeypatch):
    import asyncio
    token = "f" * 32
    monkeypatch.setenv("ROLETRAIL_CRAWL_ATTEMPT", token)
    row = _row()
    crawl._write_lines(tmp_path / "crawl-input.jsonl", [row])
    out = tmp_path / "crawl-css.jsonl"
    old = dict(row, state="extracted", items=[])
    crawl._write_lines(out, [old])
    monkeypatch.setattr(worker, "_load", lambda *a: "<main/>")
    asyncio.run(worker.run(tmp_path, None))
    attempt = out.with_suffix(f".{token}.pending")
    assert list(crawl._lines(attempt)) == [old]
    attempt.write_bytes(b'{"ok":1}\n{"unfinished":')
    assert list(crawl._lines(out)) == [old]
    crawl._checkpoint(attempt, out)
    attempt.write_bytes(b'{"late":1}\n')
    assert list(crawl._lines(out)) == [{"ok": 1}]


def test_actual_css_extraction_handles_comments_and_button():
    pytest.importorskip("crawl4ai")
    result = worker.extract(worker.strategy(), "https://example.org",
                            '<article><!--header--><h3>ML Engineer</h3><a href="/job/990">Apply</a></article>')
    assert result[0]["title"] == "ML Engineer" and result[0]["link"] == "/job/990"


def test_pilot_filter_counts_real_roles_across_sources_only_for_owner(tmp_path, monkeypatch):
    from jobfinder import employer_jobs as jobs
    monkeypatch.setattr(jobs.config, "ROOT", tmp_path)
    monkeypatch.setattr(jobs.config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(jobs.config, "hosted", lambda: False)
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / jobs.PILOT_FILE).write_text(
        "Company,Supplied URL,Review step\nAcme,https://example.org/careers,Compare alternate\n"
        "Other,https://other.test/roles,Confirm identity\n", encoding="utf8")
    job = dict(company="Acme", source="page:verified", title="Software Engineer",
               location="Bengaluru", via_crawl4ai=True, url="https://example.org/jobs/252")
    postings = [(job, {"Acme"}), (dict(job, company="Other", source="greenhouse:other",
                                      via_crawl4ai=False), {"Other"})]
    monkeypatch.setattr(jobs, "snapshot", lambda: ({"Acme", "Other"}, postings, {"Acme": 1, "Other": 1}))
    result = jobs.search(scope="pilot", india=True)
    assert result["pilot_size"] == result["count"] == result["groups"]["pilot"] == 1
    assert result["items"][0]["source"] == "Verified job page · Crawl4AI"
    assert jobs.search(q="crawl4ai")["count"] == 1
    monkeypatch.setattr(jobs.config, "hosted", lambda: True)
    assert jobs.search(scope="pilot")["count"] == 0
    assert "pilot_size" not in jobs.search()


def test_partial_browser_run_preserves_current_evidence_without_renewing_it(tmp_path):
    row = dict(_row(), render=True)
    url = "https://example.org/jobs/12345"
    old = dict(company=row["company"], source_url=row["url"], url=url, method="browser",
               title="Junior Developer", checked_at=(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat())
    crawl._write_lines(tmp_path / "rendered-leads.jsonl", [
        old, dict(old, company="Other"), dict(old, source_url="https://example.org/else", url=url+"2"),
        dict(old, checked_at="2000-01-01T00:00:00Z", url=url+"3")])
    crawl._write_lines(tmp_path / "crawl-css.jsonl", [dict(row, state="extracted", items=[])])
    for outputs in ([], [dict(row, state="TimeoutError")]):
        crawl._write_lines(tmp_path / "crawl-browser.jsonl", outputs)
        report = crawl.merge([row], tmp_path)
        assert report["state"] == "partial" and report["browser_incomplete"] == 1
        assert list(crawl._lines(tmp_path / "rendered-leads.jsonl")) == [old]
    crawl._write_lines(tmp_path / "crawl-browser.jsonl", [dict(row, state="extracted", items=[])])
    assert crawl.merge([row], tmp_path)["state"] == "complete"
    assert not list(crawl._lines(tmp_path / "rendered-leads.jsonl"))


def test_progress_replace_retries_sharing_violations_and_fails_closed(tmp_path, monkeypatch):
    from pathlib import Path
    from unittest.mock import Mock
    path = tmp_path / "watch-progress.json"
    source_watch._write(path, {"checked": 0})
    replace = Path.replace
    attempts = []
    def locked(temp, target):
        attempts.append(target)
        if len(attempts) <= 2:
            raise PermissionError("sharing violation")
        return replace(temp, target)
    monkeypatch.setattr(source_watch.time, "sleep", lambda _: None)
    monkeypatch.setattr(Path, "replace", locked)
    source_watch._write(path, {"checked": 20})
    assert attempts == [path] * 3
    fail = Mock(side_effect=PermissionError())
    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(PermissionError):
        source_watch._write(path, {"checked": 40})
    assert fail.call_count == 6 and source_watch._read(path) == {"checked": 20}


def test_checkpoint_survives_a_busy_progress_display(tmp_path, monkeypatch):
    import asyncio
    seeds = {f"https://example.org/{i}": [] for i in range(21)}
    monkeypatch.setattr(source_watch, "root", lambda: tmp_path)
    monkeypatch.setattr(source_watch, "inventory", lambda: seeds)
    monkeypatch.setattr(source_watch, "_manual", lambda _: True)
    original = source_watch._write

    def busy(path, row):
        if row["checked"] == 20:
            raise PermissionError()
        original(path, row)

    monkeypatch.setattr(source_watch, "_write", busy)
    assert asyncio.run(source_watch.scan())
    assert {r["seed"] for r in source_watch.records(tmp_path / "live.jsonl")} == set(seeds)
    assert source_watch._read(tmp_path / "watch-progress.json")["checked"] == 21
