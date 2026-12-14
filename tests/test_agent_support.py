"""Offline tests for evidence-only answers, explicit model ranking and review dates."""

from datetime import date, timedelta
import json
from uuid import uuid4

import pytest

from jobfinder import llm, store, tracker
from tests.test_agent_team import HEADERS, JOB, PATH, browser as browser, dispatch

MASTER = ("Sample Engineer\nsample@example.test\nExperience\n"
          "- Built Python services.\n- Optimized Python queues.\n- Wrote SQL queries.\n"
          "- Python project at https://example.test/code")
QUESTION = "Describe a Python project."


def approved(client, *, approve=True):
    with store.session() as conn:
        store.upsert_job(conn, JOB)
    data = {"job": JOB.fingerprint, "master": MASTER, "jd": JOB.description}
    version = client.post("/api/resume/versions", headers=HEADERS, json=data).json()["id"]
    if approve:
        client.post(f"/api/resume/versions/{version}/approve", headers=HEADERS,
                    json={"reviewed": True}).raise_for_status()
    return {"job": JOB.fingerprint, "version": version, "agent": "screening",
            "question": QUESTION, "request_id": str(uuid4())}


def ask(client, payload):
    result = client.post(PATH + "/run", json=payload, headers=HEADERS)
    result.raise_for_status()
    return result.json()


def test_answers_local_only_and_receipt_does_not_copy_private_text(browser, monkeypatch):
    monkeypatch.setattr(llm, "call_llm", lambda *_a, **_kw: pytest.fail("unexpected model request"))
    payload = approved(browser)
    result = ask(browser, payload)
    assert result["status"] == "review" and result["answer"] == "Built Python services."
    assert "line 4" in result["summary"] and "Local match" in result["summary"]
    assert result == ask(browser, payload)
    history = browser.get(PATH).json()["history"]
    assert len(history) == 1 and "answer" not in history[0]
    assert QUESTION not in str(history) and result["answer"] not in str(history)
    assert browser.post(PATH + "/run", headers=HEADERS,
                        json={**payload, "question": "Another Python project?"}).status_code == 409
    assert browser.post(PATH + "/run", headers=HEADERS,
                        json={**payload, "use_ai": True}).status_code == 409
    assert browser.post(PATH + "/run", headers=HEADERS,
                        json={**payload, "agent": "manager"}).status_code == 422


@pytest.mark.parametrize("question", ["Expected salary in a Python role?", "How many years of Python?",
                                      "Tell us about Rust", "Describe Python and Rust work",
                                      "Will you need sponsorship?", "Tell us about yourself."])
def test_unverified_or_personal_questions_need_user_input(browser, monkeypatch, question):
    monkeypatch.setattr(llm, "call_llm", lambda *_a, **_kw: pytest.fail("unexpected model request"))
    result = ask(browser, {**approved(browser), "question": question, "use_ai": True})
    assert result["status"] == "blocked" and "answer" not in result


@pytest.mark.parametrize("reply,expected", [
    ('{"line": 5}', "Optimized Python queues."),
    ('{"line": 6}', "Built Python services."),
    ('{"line": 5, "answer": "Invented claim"}', "Built Python services."),
    ("Invented claim", "Built Python services."),
    (None, "Built Python services."),
])
def test_opt_in_only_ranks_matching_bullets_and_retries_once(browser, monkeypatch, reply, expected):
    requests = []

    def rank(_system, prompt, **kwargs):
        requests.append((json.loads(prompt), kwargs))
        if reply is None:
            raise llm.LLMError("private-key-detail")
        return reply

    monkeypatch.setattr(llm, "call_llm", rank)
    payload = {**approved(browser), "use_ai": True}
    result = ask(browser, payload)
    assert result["answer"] == expected
    assert "private-key-detail" not in str(result) and "Invented claim" not in str(result)
    assert ask(browser, payload) == result
    assert requests == [({"question": QUESTION, "excerpts": {
        "4": "Built Python services.", "5": "Optimized Python queues."}}, {"max_tokens": 40, "retries": 1})]
    with store.session() as conn:
        assert not conn.execute("SELECT * FROM applications").fetchall()
        assert not conn.execute("SELECT * FROM outreach_log").fetchall()


def test_stale_or_unapproved_answer_is_held(browser, monkeypatch):
    monkeypatch.setattr(llm, "call_llm", lambda *_a, **_kw: pytest.fail("unexpected model request"))
    payload = approved(browser, approve=False)
    assert ask(browser, {**payload, "use_ai": True})["status"] == "blocked"
    browser.post(f"/api/resume/versions/{payload['version']}/approve", headers=HEADERS,
                 json={"reviewed": True}).raise_for_status()
    fresh = {**payload, "request_id": str(uuid4())}
    assert ask(browser, fresh)["answer"]
    with store.session() as conn:
        conn.execute("UPDATE jobs SET status='closed'")
    assert "answer" not in ask(browser, fresh)
    changed = ask(browser, {**fresh, "use_ai": True, "request_id": str(uuid4())})
    assert changed["status"] == "blocked" and "answer" not in changed


@pytest.mark.parametrize("update,word", [
    ("none", "Consider reviewing"), ("schedule", "Nothing is due today"),
    ("done", "Follow-up completed"), ("cancel", "Follow-up cancelled"),
    ("interview", "invitation"), ("reply", "response is recorded"),
    ("rejected", "No follow-up is pending"), ("offer", "No follow-up is pending"),
])
def test_follow_up_preserves_dates_and_never_sends(browser, monkeypatch, update, word):
    monkeypatch.setattr(llm, "call_llm", lambda *_a, **_kw: pytest.fail("unexpected model request"))
    with tracker.session(write=True) as conn:
        record = tracker.add_discovered(conn, store.upsert_job(conn, JOB)[0])
        tracker.record_sent(conn, record, at="2025-02-01T10:30Z", channel="careers_page", source="none")
        if update in {"done", "cancel", "schedule"}:
            tracker.action(conn, record, "schedule", (date.today() + timedelta(days=5)).isoformat())
            if update != "schedule":
                tracker.action(conn, record, update, "portal")
        elif update == "reply":
            tracker.action(conn, record, "reply", "2025-02-03T10:00Z")
        elif update != "none":
            tracker.action(conn, record, "stage", update)
        before = dict(tracker.row(conn, record))
        events = conn.execute("SELECT COUNT(*) FROM tracker_history").fetchone()[0]
    agents = browser.get(PATH, params={"job": JOB.fingerprint}).json()["agents"]
    assert all(card["status"] != "ready" for card in agents
               if card["id"] in {"screening", "email", "linkedin", "resume"})
    result = dispatch(browser, "manager", job=JOB.fingerprint).json()
    assert result["agent"] == "follow_up" and word in result["summary"]
    assert result["href"] == f"/tracker?id={record}#record"
    cycle = browser.post(PATH + "/cycle", json={"request_id": str(uuid4()), "job": JOB.fingerprint},
                         headers=HEADERS).json()
    assert word in cycle["stop_reason"] and cycle["next_href"] == result["href"]
    with tracker.session() as conn:
        assert dict(tracker.row(conn, record)) == before
        assert events == conn.execute("SELECT COUNT(*) FROM tracker_history").fetchone()[0]
        assert not conn.execute("SELECT * FROM outreach_log").fetchall()


def test_pending_portal_attempt_blocks_answers_and_alternative_route(browser, monkeypatch):
    from jobfinder import portal

    monkeypatch.setattr(llm, "call_llm", lambda *_a, **_kw: pytest.fail("unexpected model request"))
    payload = approved(browser)
    with store.session() as conn:
        portal._schema(conn)
        conn.execute("""INSERT INTO portal_attempts(job, target, version, sha, expires, contact_hash, state)
                        VALUES(?,?,?,?,?,?,?)""",
                     (JOB.fingerprint, JOB.url, payload["version"], "a"*64, 1, "b"*64, "pending"))
    assert ask(browser, {**payload, "use_ai": True})["status"] == "blocked"
    result = dispatch(browser, "manager", job=JOB.fingerprint).json()
    assert "pending Lever" in result["summary"]
    assert result["href"].startswith("/autofill?job=")


def test_no_key_means_local_ranking_and_no_provider_request(browser, monkeypatch):
    monkeypatch.setattr(llm, "check_key", lambda *_: (False, "Missing credential"))
    result = ask(browser, {**approved(browser), "use_ai": True, "question": "Discuss Python queues."})
    assert result["answer"] == "Optimized Python queues."
    assert "local match" in result["summary"] and "Missing credential" not in result["summary"]


def test_v1_manager_omits_x_from_social_task(browser, monkeypatch):
    from jobfinder import collection, config

    monkeypatch.setattr(config, "X_SEARCH_ENABLED", False)
    collection.configure("telegram", True, now=10)
    scopes = []

    def run_due(*, sources):
        scopes.append(set(sources))
        return {"telegram": "ok"}

    monkeypatch.setattr(collection, "run_due", run_due)
    assert dispatch(browser, "social").json()["status"] == "completed"
    assert scopes == [{"gmail", "telegram", "instagram"}]
