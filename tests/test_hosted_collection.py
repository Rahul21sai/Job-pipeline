"""Offline public-board fixtures exercise the real shared persistence pipeline."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
import asyncio
import json
import time

import pytest
import requests

import jf
from jobfinder import config, hosted_collection as hosted, profile, store


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.delenv("JF_HOSTED", raising=False)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "owner.db")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DEFAULT_MASTER_TEX", str(tmp_path / "missing-master.tex"))
    return profile.Profile(target_titles=["Software Engineer"], locations=["Bengaluru", "India"],
                           avoid_titles=config.DEFAULT_AVOID_TITLES)


def payload(url, *, job_id="123", title="Software Engineer", posted="2026-12-01"):
    if "ashbyhq" in url:
        return {"jobs": [{"id": job_id, "title": title, "location": "Bengaluru, India",
                          "jobUrl": f"https://jobs.ashbyhq.com/g2/{job_id}",
                          "publishedAt": posted + "T08:00:00Z",
                          "descriptionPlain": "Build backend systems. Requires 0-2 years."}]}
    token = "hackerrank" if "hackerrank" in url else "observeai"
    return {"jobs": [{"id": job_id, "title": title,
                      "location": {"name": "Bengaluru, India"},
                      "absolute_url": f"https://job-boards.greenhouse.io/{token}/jobs/{job_id}",
                      "updated_at": posted + "T08:00:00Z", "first_published": "2026-11-30T01:00:00Z",
                      "content": "<p>Build backend systems. Requires 0-2 years.</p>"}]}


def test_initial_scan_uses_real_adapter_contract_without_a_resume(owner):
    seen = []

    def get(url):
        seen.append(url)
        return payload(url)

    result = hosted.run_scan(fetch_json=get)
    assert result["state"] == "done" and result["scan_state"] == "ok"
    assert (result["found"], result["unique"], result["new"]) == (3, 3, 3)
    assert seen == [board.url for board in hosted.BOARDS]
    assert "?content=true" in seen[0]
    with store.session() as conn:
        rows = conn.execute("SELECT * FROM jobs ORDER BY company").fetchall()
        assert {row["company"] for row in rows} == {"G2", "HackerRank", "Observe.AI"}
        assert all(row["fingerprint"].startswith("board:") for row in rows)
        assert all(row["posted_at"] == "2026-12-01" for row in rows)
        assert {row["first_published"] for row in rows if row["source"].startswith("greenhouse:")} == {"2026-11-30"}
        assert all("0-2 years" in row["description"] for row in rows)
        assert conn.execute("SELECT COUNT(*) FROM market_catalog").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM hosted_scan_lease").fetchone()[0] == 0
    assert hosted.status()["run_id"] == result["run_id"]


def test_partial_failure_and_reimport_preserve_identity_dates_and_prior_rows(owner):
    first = hosted.run(owner, fetch_json=payload)
    with store.session() as conn:
        original = {row["source"]: dict(row) for row in conn.execute("SELECT * FROM jobs")}

    def partial(url):
        if "observeai" in url:
            raise requests.Timeout("must not persist a secret URL or response")
        # A title change on the same requisition must not create another job.
        return payload(url, title="Software Engineer II", posted="2026-12-02")

    result = hosted.run(owner, fetch_json=partial)
    assert result["state"] == "partial"
    assert (result["successful"], result["failures"], result["new"]) == (2, 1, 0)
    assert result["run_id"] != first["run_id"]
    with store.session() as conn:
        current = {row["source"]: dict(row) for row in conn.execute("SELECT * FROM jobs")}
        assert len(current) == 3
        for source, row in current.items():
            assert row["id"] == original[source]["id"]
            assert row["first_seen"] == original[source]["first_seen"]
        assert current["greenhouse:observeai"] == original["greenhouse:observeai"]
        assert current["greenhouse:hackerrank"]["posted_at"] == "2026-12-02"
        receipt = conn.execute("SELECT * FROM workbench_runs WHERE id=?", (result["run_id"],)).fetchone()
        assert receipt["finished"] and receipt["scan_state"] == "partial"
    persisted = hosted.status(result["run_id"])
    assert persisted["sources"] == result["sources"]
    assert "timed out" in " ".join(persisted["notes"])
    assert "secret" not in json.dumps(persisted)


def test_all_failed_keeps_existing_jobs_and_is_not_success(owner):
    hosted.run(owner, fetch_json=payload)

    def fail(_url):
        raise requests.ConnectionError("unavailable")

    result = hosted.run_scan(owner, fetch_json=fail)
    assert result["state"] == "error" and result["scan_state"] == "failed"
    assert result["successful"] == 0 and result["failures"] == 3
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 3


def test_zero_jobs_is_a_successful_source_and_scope_cannot_expand(owner):
    result = hosted.run(owner, board_scope=["ashby:g2"], fetch_json=lambda _: {"jobs": []})
    assert result["state"] == "ok" and result["successful"] == 1
    assert result["found"] == 0
    for scope in (["greenhouse:unverified"], [], "ashby:g2"):
        with pytest.raises(ValueError):
            hosted.run(owner, board_scope=scope, fetch_json=payload)


def test_concurrent_requests_share_one_persistent_reservation(owner):
    entered, release = Event(), Event()
    calls = []

    def blocked(url):
        calls.append(url)
        entered.set()
        assert release.wait(5)
        return payload(url)

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(hosted.run, owner, board_scope=["ashby:g2"], fetch_json=blocked)
        assert entered.wait(5)
        try:
            second = hosted.run(owner, board_scope=["ashby:g2"], fetch_json=payload)
            assert second["state"] == "busy"
            assert hosted.status(second["run_id"])["state"] == "running"
        finally:
            release.set()
        completed = first.result(timeout=5)
    assert completed["state"] == "ok" and second["run_id"] == completed["run_id"]
    assert len(calls) == 1


def test_expired_request_cannot_write_or_release_a_successor_lease(owner):
    now = [1000.0]
    successor = []

    def replaced(url):
        now[0] += hosted.LEASE_SECONDS + 1
        successor.append(hosted._reserve(lambda: now[0]))
        return payload(url)

    result = hosted.run(owner, board_scope=["ashby:g2"], fetch_json=replaced, clock=lambda: now[0])
    assert result["state"] == "interrupted"
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
        lease = conn.execute("SELECT * FROM hosted_scan_lease").fetchone()
        assert (lease["token"], lease["run_id"]) == successor[0]
        assert conn.execute("SELECT scan_state FROM workbench_runs WHERE id=?",
                            (successor[0][1],)).fetchone()[0] == "running"


def test_expiry_without_successor_finishes_an_interrupted_receipt(owner):
    now = [1000.0]

    def expired(url):
        now[0] += hosted.LEASE_SECONDS + 1
        return payload(url)

    result = hosted.run(owner, board_scope=["ashby:g2"], fetch_json=expired, clock=lambda: now[0])
    assert result["state"] == "interrupted" and result["finished"]
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM hosted_scan_lease").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0


def test_bad_or_oversized_board_does_not_block_healthy_boards(owner, monkeypatch):
    monkeypatch.setattr(hosted, "MAX_ROWS_PER_BOARD", 1)

    def get(url):
        if "hackerrank" in url:
            return {"jobs": payload(url)["jobs"] * 2}
        if "observeai" in url:
            return {"jobs": "not a list"}
        return payload(url)

    result = hosted.run(owner, fetch_json=get)
    assert result["state"] == "partial" and result["received"] == 1
    assert "board row limit exceeded" in " ".join(result["notes"])
    assert "Invalid public board response" in " ".join(result["notes"])


class Response:
    status_code = 200
    headers = {}

    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.closed = True

    def raise_for_status(self):
        pass

    async def aiter_bytes(self, chunk_size):
        assert chunk_size == 8192
        for chunk in self.chunks:
            yield chunk


class Client:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    def stream(self, method, url):
        assert method == "GET" and url in {board.url for board in hosted.BOARDS}
        return self.response


def test_transport_enforces_timeouts_no_redirects_and_response_size(monkeypatch):
    response = Response([b'{"jobs": []}'])
    calls = []

    def client(**kwargs):
        calls.append(kwargs)
        return Client(response)

    monkeypatch.setattr(hosted.httpx, "AsyncClient", client)
    assert hosted._bounded_json(hosted.BOARDS[0].url, deadline=35, monotonic=lambda: 0) == {"jobs": []}
    assert calls[0]["timeout"].connect == 3 and calls[0]["timeout"].read == 6
    assert calls[0]["follow_redirects"] is False
    assert response.closed
    monkeypatch.setattr(hosted, "MAX_RESPONSE_BYTES", 4)
    with pytest.raises(hosted.CollectionLimit, match="size"):
        hosted._bounded_json(hosted.BOARDS[0].url, deadline=35, monotonic=lambda: 0)
    with pytest.raises(ValueError, match="Unapproved"):
        hosted._bounded_json("https://localhost/private", deadline=35, monotonic=lambda: 0)
    with pytest.raises(hosted.CollectionLimit, match="budget"):
        hosted._bounded_json(hosted.BOARDS[0].url, deadline=35, monotonic=lambda: 35)


def test_response_deadline_cancels_a_stalled_stream_and_closes_it(monkeypatch):
    class Stalled(Response):
        async def aiter_bytes(self, chunk_size):
            yield b"{"
            await asyncio.Event().wait()

    response = Stalled([])
    monkeypatch.setattr(hosted.httpx, "AsyncClient", lambda **kwargs: Client(response))
    with pytest.raises(hosted.CollectionLimit, match="budget"):
        hosted._bounded_json(hosted.BOARDS[0].url, deadline=time.monotonic() + 0.02,
                             monotonic=time.monotonic)
    assert response.closed


def test_network_deadline_skips_remaining_sources(owner):
    now = [0.0]
    calls = []

    def slow(url):
        calls.append(url)
        now[0] += hosted.NETWORK_BUDGET_SECONDS + 1
        return payload(url)

    result = hosted.run(owner, fetch_json=slow, monotonic=lambda: now[0])
    assert len(calls) == 1
    assert result["state"] == "partial" and result["failures"] == 2


def test_sweep_explicit_runner_and_short_transactions_preserve_results(owner, monkeypatch):
    postings = hosted.ats_boards.greenhouse("hackerrank", get_json=payload)
    postings += hosted.ats_boards.ashby("g2", get_json=payload)
    seen = []

    def guard(conn):
        assert conn.in_transaction
        seen.append(True)

    def forbidden(*args):
        pytest.fail("Hosted sweep must not call the unbounded configured runner")

    monkeypatch.setattr(jf, "run_sources", forbidden)
    result = jf._sweep(owner, classify=False, fetch_jds=False, verbose=False,
                       source_runner=lambda *_: (postings, ["fixture: 2 posting(s)"]),
                       write_guard=guard, write_batch_size=1)
    assert result.new_count == 2 and len(seen) == 6
    assert sum(map(len, result.buckets.values())) == 2


def test_catalog_deduplication_spans_write_batches_and_keeps_source_history(owner):
    strong = hosted.ats_boards.greenhouse("hackerrank", get_json=payload)[0]
    strong.catalog_only = True
    weak = replace(strong, description="Summary.", description_is_summary=True,
                   url="https://job-boards.greenhouse.io/hackerrank/jobs/456")
    jf._sweep(owner, classify=False, fetch_jds=False, verbose=False,
              source_runner=lambda *_: ([strong, weak], ["fixture: 2 posting(s)"]),
              write_batch_size=1)
    with store.session() as conn:
        catalog = conn.execute("SELECT * FROM market_catalog").fetchall()
        assert len(catalog) == 1 and catalog[0]["description"] == strong.description
        history = conn.execute("SELECT url FROM vacancy_source_history").fetchall()
        assert {row["url"] for row in history} == {strong.url, weak.url}
