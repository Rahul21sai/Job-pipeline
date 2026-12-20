"""Synthetic full-index timing and pagination checks. No external data or requests."""
from collections import Counter
from concurrent.futures import Future
from datetime import datetime, timezone

import pytest

from jobfinder import config, employer_jobs as jobs


def test_full_request_waits_for_shared_build_but_never_returns_a_sample(monkeypatch):
    waits = []
    monkeypatch.setattr(config, "hosted", lambda: True)  # No local pilot list.
    monkeypatch.setattr(jobs, "_saved_sample", lambda: pytest.fail("sample on full request"))

    class Cold:
        def result(self, *, timeout):
            waits.append(timeout)
            if len(waits) == 1:
                raise TimeoutError
            return ({"One": {}}, [], Counter())

    future = Cold()
    monkeypatch.setattr(jobs, "_request_snapshot", lambda: (None, future))
    result = jobs.search(scope="companies")
    assert waits == [10, 35] and "sample" not in result and "refreshing" not in result
    assert result["employers"] == 1 and result["count"] == 0
    failed = Future()
    failed.set_exception(TimeoutError())
    monkeypatch.setattr(jobs, "_request_snapshot", lambda: (None, failed))
    with pytest.raises(TimeoutError):
        jobs.search(scope="companies")


def test_cold_build_releases_waiters_before_preview_write_and_rejects_obsolete_results(monkeypatch):
    result = ({"One": {}}, [], Counter())
    future = Future()
    monkeypatch.setattr(jobs, "_cache", {"pending": future})
    monkeypatch.setattr(jobs, "_index", lambda: result)
    monkeypatch.setattr(jobs, "_revision", lambda: "current")
    saved = []
    monkeypatch.setattr(jobs, "_save_sample", lambda *_: saved.append(future.done()))
    jobs._build(future, "current")
    assert saved == [True] and future.result() is result
    for revision, invalidated in [("old", False), ("current", True)]:
        future = Future()
        jobs._cache.clear()
        if not invalidated:
            jobs._cache["pending"] = future
        jobs._build(future, revision)
        with pytest.raises(TimeoutError):
            future.result()
        assert saved == [True] and "result" not in jobs._cache


def test_repeated_pages_preserve_exact_counts_until_expiry_or_filter_change(monkeypatch):
    start = 1_800_000_000
    now = [start]
    monkeypatch.setattr(jobs.time, "time", lambda: now[0])
    monkeypatch.setattr(config, "hosted", lambda: True)
    calls = []
    monkeypatch.setattr(jobs, "_early_title", lambda name: calls.append(name) or True)
    postings = []
    for i in range(65):
        seen = start - jobs.DAY + 2 if i == 1 else start
        job = dict(title=f"Job {i}", source="greenhouse:one", company="One", location="India",
                   url=f"https://example.org/jobs/{i}", source_expires_at=start + 1 if not i else None,
                   last_seen=datetime.fromtimestamp(seen, timezone.utc).isoformat())
        postings.append((job, {"One"} if i else {"Other"}))
    result = ({"One": {}, "Other": {}}, postings, Counter(One=64, Other=1))
    monkeypatch.setattr(jobs, "_cache", {"result": result})
    monkeypatch.setattr(jobs, "_request_snapshot", lambda: (result, None))
    a = jobs.search(scope="companies", early=True)
    a["items"][0]["title"] = "Changed by caller"
    a["groups"]["all"] = 0
    b = jobs.search(scope="companies", early=True, offset=60)
    assert b["count"] == b["groups"]["all"] == 65 and b["with_jobs"] == 2
    assert len(b["items"]) == 5 and len(calls) == 65
    assert jobs.search(scope="companies", early=True)["items"][0]["title"] == "Job 0"
    assert jobs.search(scope="companies", early=True, employer="Other")["count"] == 1
    assert jobs.search(scope="companies", early=True, q="job 50")["count"] == 1

    now[0] += 1  # Explicit publisher deadline.
    after = jobs.search(scope="companies", early=True)
    assert after["count"] == 64 and after["with_jobs"] == 1
    assert after["items"][0]["title"] == "Job 1"
    now[0] += 1  # 24-hour observation deadline.
    after = jobs.search(scope="companies", early=True)
    assert after["count"] == 63 and after["items"][0]["title"] == "Job 2"
    assert jobs.search(scope="companies", early=True, offset=500)["offset"] == 60
    now[0] = start  # Re-evaluate if the system clock moved backwards.
    assert jobs.search(scope="companies", early=True)["count"] == 65
    jobs.invalidate()
    assert not jobs._cache


def test_date_pilot_and_posting_generation_are_part_of_page_selection(monkeypatch):
    monkeypatch.setattr(jobs, "_cache", {})
    today = datetime.now(timezone.utc).date()
    job = dict(source="greenhouse:one", title="A", posted_at=today.isoformat(), company="One")
    postings = [(job, {"One"})]

    def select(entries, day, pilot):
        jobs._cache["active"] = (0, 1, ({}, entries, {}))
        return jobs._select(entries, "pilot", "", False, 1, False, (), day, frozenset(pilot))[0]

    assert select(postings, today, {"One"}) == [job]
    assert select(postings, today, {"Other"}) == []
    assert select(postings, today, {"One"}) == [job]
    assert select(postings, today.replace(year=today.year + 4), {"One"}) == []
    assert select(postings, today, {"One"}) == [job]
    assert select([], today, {"One"}) == []
