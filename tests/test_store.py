import json

import pytest

from jobfinder import store
from jobfinder.discover.base import JobPosting


@pytest.fixture
def conn(tmp_path):
    connection = store.connect(tmp_path / "test.db")
    yield connection
    connection.close()


def posting(**overrides) -> JobPosting:
    fields = dict(source="adzuna", company="Amazon",
                  title="Software Development Engineer",
                  location="Bengaluru, India",
                  url="https://example.com/1", description="Java, AWS, REST")
    fields.update(overrides)
    return JobPosting(**fields)


class TestUpsertJob:
    def test_insert_then_recognise(self, conn):
        job_id, is_new = store.upsert_job(conn, posting())
        assert is_new
        again_id, is_new_again = store.upsert_job(conn, posting())
        assert not is_new_again
        assert again_id == job_id

    def test_same_posting_from_a_different_source_collapses(self, conn):
        """The point of fingerprinting on company+title+location rather than
        URL: an aggregator hit and the company's own board are one job."""
        store.upsert_job(conn, posting(source="adzuna", url="https://adzuna/x"))
        _, is_new = store.upsert_job(conn, posting(
            source="greenhouse:amazon", url="https://amazon.jobs/y"))
        assert not is_new
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1

    def test_company_suffix_noise_does_not_split_a_job(self, conn):
        store.upsert_job(conn, posting(company="Acme Technologies Pvt Ltd"))
        _, is_new = store.upsert_job(conn, posting(company="Acme"))
        assert not is_new

    def test_initialised_company_names_match(self, conn):
        """J.P. Morgan and JP Morgan are one employer, not two."""
        store.upsert_job(conn, posting(company="J.P. Morgan Chase & Co."))
        _, is_new = store.upsert_job(conn, posting(company="JP Morgan Chase"))
        assert not is_new

    def test_different_title_is_a_different_job(self, conn):
        store.upsert_job(conn, posting())
        _, is_new = store.upsert_job(conn, posting(title="Backend Engineer"))
        assert is_new

    def test_refresh_fills_in_a_longer_description(self, conn):
        job_id, _ = store.upsert_job(conn, posting(description="short"))
        store.upsert_job(conn, posting(description="a much longer description"))
        assert store.get_job(conn, job_id)["description"] == \
               "a much longer description"

    def test_refresh_does_not_blank_an_existing_description(self, conn):
        job_id, _ = store.upsert_job(conn, posting(description="real text"))
        store.upsert_job(conn, posting(description=""))
        assert store.get_job(conn, job_id)["description"] == "real text"

    def test_fit_score_is_stored_and_ordered(self, conn):
        store.upsert_job(conn, posting(title="A", fit_score=40.0))
        store.upsert_job(conn, posting(title="B", fit_score=90.0))
        store.upsert_job(conn, posting(title="C", fit_score=65.0))
        assert [r["title"] for r in store.list_jobs(conn)][:3] == ["B", "C", "A"]

    def test_min_score_filter(self, conn):
        store.upsert_job(conn, posting(title="A", fit_score=40.0))
        store.upsert_job(conn, posting(title="B", fit_score=90.0))
        assert [r["title"] for r in store.list_jobs(conn, min_score=60)] == ["B"]


class TestDisplayFieldsAreRefreshed:
    """The fingerprint normalises company/title/location, so "veeva" and
    "Veeva" collapse to one row. The stored display name must track the source
    rather than staying whatever was seen first."""

    def test_company_display_name_is_updated(self, conn):
        job_id, _ = store.upsert_job(conn, posting(company="veeva"))
        store.upsert_job(conn, posting(company="Veeva"))
        assert store.get_job(conn, job_id)["company"] == "Veeva"
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1

    def test_fit_reasons_are_refreshed(self, conn):
        job_id, _ = store.upsert_job(conn, posting(fit_score=50.0,
                                                  fit_reasons=["old rule"]))
        store.upsert_job(conn, posting(fit_score=80.0,
                                       fit_reasons=["new rule"]))
        row = store.get_job(conn, job_id)
        assert json.loads(row["fit_reasons"]) == ["new rule"]
        assert row["fit_score"] == 80.0


class TestApplications:
    def test_record_and_list(self, conn):
        job_id, _ = store.upsert_job(conn, posting())
        app_id = store.record_application(
            conn, job_id=job_id, company="Amazon", role="SDE",
            keywords=["Java", "AWS"], ats_coverage=85.0, page_count=1)
        rows = store.list_applications(conn)
        assert len(rows) == 1
        assert rows[0]["id"] == app_id
        assert rows[0]["outcome"] == "prepared"
        assert rows[0]["ats_coverage"] == 85.0

    def test_keywords_round_trip_as_json(self, conn):
        store.record_application(conn, company="X", role="Y",
                                 keywords=["a", "b"])
        assert json.loads(store.list_applications(conn)[0]["keywords"]) == \
               ["a", "b"]

    def test_guard_report_round_trips(self, conn):
        report = [{"name": "fabrication", "passed": True, "problems": []}]
        store.record_application(conn, company="X", role="Y",
                                 guard_report=report)
        stored = store.list_applications(conn)[0]["guard_report"]
        assert json.loads(stored)[0]["name"] == "fabrication"

    def test_set_outcome(self, conn):
        app_id = store.record_application(conn, company="X", role="Y")
        store.set_outcome(conn, app_id, "interview")
        assert store.list_applications(conn)[0]["outcome"] == "interview"

    def test_invalid_outcome_is_rejected(self, conn):
        app_id = store.record_application(conn, company="X", role="Y")
        with pytest.raises(ValueError):
            store.set_outcome(conn, app_id, "maybe")


class TestMarketSignal:
    """The payoff for keeping discovery and tailoring in one store."""

    def test_keyword_frequency_ranks_across_applications(self, conn):
        store.record_application(conn, company="A", role="r",
                                 keywords=["Java", "AWS", "Docker"])
        store.record_application(conn, company="B", role="r",
                                 keywords=["Java", "AWS"])
        store.record_application(conn, company="C", role="r", keywords=["Java"])
        frequency = dict(store.keyword_frequency(conn))
        assert frequency["java"] == 3
        assert frequency["aws"] == 2
        assert frequency["docker"] == 1
        assert store.keyword_frequency(conn)[0][0] == "java"

    def test_keyword_frequency_is_case_insensitive(self, conn):
        store.record_application(conn, company="A", role="r", keywords=["Java"])
        store.record_application(conn, company="B", role="r", keywords=["java"])
        assert dict(store.keyword_frequency(conn))["java"] == 2

    def test_malformed_keywords_do_not_break_the_report(self, conn):
        store.record_application(conn, company="A", role="r", keywords=["Java"])
        conn.execute("INSERT INTO applications (company, role, keywords, "
                     "created_at, updated_at, outcome) "
                     "VALUES ('B','r','not json','x','x','prepared')")
        assert dict(store.keyword_frequency(conn))["java"] == 1

    def test_coverage_by_outcome(self, conn):
        store.record_application(conn, company="A", role="r",
                                 ats_coverage=90.0, outcome="interview")
        store.record_application(conn, company="B", role="r",
                                 ats_coverage=80.0, outcome="interview")
        store.record_application(conn, company="C", role="r",
                                 ats_coverage=40.0, outcome="rejected")
        rows = {r["outcome"]: r for r in store.coverage_by_outcome(conn)}
        assert rows["interview"]["n"] == 2
        assert rows["interview"]["avg_cov"] == 85.0
        assert rows["rejected"]["avg_cov"] == 40.0


class TestSchema:
    def test_connect_is_idempotent(self, tmp_path):
        path = tmp_path / "x.db"
        store.connect(path).close()
        connection = store.connect(path)
        connection.execute("SELECT COUNT(*) FROM jobs")
        connection.close()

    def test_session_commits(self, tmp_path):
        path = tmp_path / "x.db"
        with store.session(path) as conn:
            store.upsert_job(conn, posting())
        with store.session(path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


# ── Req Radar: eligibility buckets and per-channel instrumentation ───────────
def test_eligibility_round_trips(tmp_path):
    with store.session(tmp_path / "t.db") as conn:
        class J:
            fingerprint, source, company = "fp1", "workday:visa", "Visa"
            title, location, url = "Software Engineer", "Bengaluru", "u"
            description, posted_at = "", "2026-09-24"
            fit_score, fit_reasons = 72.0, []
        jid, _ = store.upsert_job(conn, J())
        store.set_eligibility(conn, jid, "eligible", ["degree-substitutable"])
        row = store.get_job(conn, jid)
        assert row["eligibility"] == "eligible"
        assert "degree-substitutable" in row["eligibility_reasons"]
        assert row["assessed_at"]


def test_list_by_eligibility_and_newly_eligible(tmp_path):
    with store.session(tmp_path / "t.db") as conn:
        for i, bucket in enumerate(["eligible", "needs_eyeball", "rejected"]):
            class J:
                fingerprint = f"fp{i}"
                source, company, title = "s", "C", "Software Engineer"
                location, url, description, posted_at = "Bengaluru", "", "", ""
                fit_score, fit_reasons = 60.0, []
            jid, _ = store.upsert_job(conn, J())
            store.set_eligibility(conn, jid, bucket, [])
        assert len(store.list_by_eligibility(conn, "eligible")) == 1
        assert len(store.newly_eligible(conn, "2000-01-01T00:00:00+00:00")) == 1
        assert len(store.newly_eligible(conn, "2999-01-01T00:00:00+00:00")) == 0


def test_response_kinds_are_validated(tmp_path):
    import pytest
    with store.session(tmp_path / "t.db") as conn:
        aid = store.record_application(conn, company="C", role="R",
                                       channel="referral")
        store.set_response(conn, aid, "human")
        with pytest.raises(ValueError):
            store.set_response(conn, aid, "maybe")


def test_channel_funnel_groups_by_channel(tmp_path):
    with store.session(tmp_path / "t.db") as conn:
        a1 = store.record_application(conn, company="A", role="R",
                                      channel="referral", outcome="interview")
        store.record_application(conn, company="B", role="R",
                                 channel="cold_apply", outcome="applied")
        store.set_response(conn, a1, "human")
        rows = {r["channel"]: r for r in store.channel_funnel(conn)}
        assert rows["referral"]["sent"] == 1
        assert rows["referral"]["interviews"] == 1
        assert rows["cold_apply"]["responded"] == 0


def test_migration_is_idempotent_on_an_existing_db(tmp_path):
    p = tmp_path / "t.db"
    with store.session(p) as conn:
        store.record_application(conn, company="C", role="R")
    with store.session(p) as conn:          # second open re-runs migration
        assert store.record_application(conn, company="D", role="R",
                                        channel="referral")


# The live data/jobfinder.db predates these columns and holds 7,379 real job
# rows from a 20-minute sweep of 28 boards. A migration that drops or recreates
# a table loses them, so the upgrade path is tested against the legacy schema
# rather than only against a fresh database.
LEGACY_SCHEMA = """
CREATE TABLE jobs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint   TEXT UNIQUE NOT NULL,
    source        TEXT NOT NULL,
    company       TEXT NOT NULL,
    title         TEXT NOT NULL,
    location      TEXT,
    url           TEXT,
    description   TEXT,
    posted_at     TEXT,
    fit_score     REAL,
    fit_reasons   TEXT,
    status        TEXT NOT NULL DEFAULT 'new',
    first_seen    TEXT NOT NULL,
    last_seen     TEXT NOT NULL
);
CREATE TABLE applications (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id         INTEGER REFERENCES jobs(id),
    company        TEXT NOT NULL,
    role           TEXT NOT NULL,
    outcome        TEXT NOT NULL DEFAULT 'prepared',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
"""


def _legacy_db(path):
    import sqlite3
    conn = sqlite3.connect(str(path))
    conn.executescript(LEGACY_SCHEMA)
    conn.execute("INSERT INTO jobs (fingerprint, source, company, title, "
                 "first_seen, last_seen) VALUES "
                 "('legacy-fp','adzuna','Visa','Software Engineer','x','x')")
    conn.execute("INSERT INTO applications (company, role, created_at, "
                 "updated_at) VALUES ('Legacy','SDE','x','x')")
    conn.commit()
    conn.close()
    return path


def test_legacy_db_upgrades_in_place_without_losing_rows(tmp_path):
    p = _legacy_db(tmp_path / "legacy.db")
    with store.session(p) as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
        assert conn.execute(
            "SELECT company FROM jobs WHERE fingerprint='legacy-fp'"
        ).fetchone()["company"] == "Visa"
        job_cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
        app_cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(applications)")}
        assert {"eligibility", "eligibility_reasons", "assessed_at"} <= job_cols
        assert {"channel", "applied_at", "first_response_at", "response_kind",
                "resume_version"} <= app_cols
        # The row that was already there must be assessable, not just present.
        jid = conn.execute("SELECT id FROM jobs WHERE fingerprint='legacy-fp'"
                           ).fetchone()["id"]
        store.set_eligibility(conn, jid, "needs_eyeball", ["no description"])
    with store.session(p) as conn:            # survived the reopen
        assert store.get_job(conn, jid)["eligibility"] == "needs_eyeball"
        assert conn.execute("SELECT COUNT(*) FROM applications"
                            ).fetchone()[0] == 1


def test_eligibility_index_exists(tmp_path):
    with store.session(tmp_path / "t.db") as conn:
        names = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        assert "idx_jobs_eligibility" in names


def test_silence_is_not_recorded_as_a_response(tmp_path):
    # `responded` counts non-null first_response_at, so stamping one for
    # 'silence' would invert the exact diagnostic this table exists for.
    with store.session(tmp_path / "t.db") as conn:
        aid = store.record_application(conn, company="A", role="R",
                                       channel="cold_apply", outcome="applied")
        store.set_response(conn, aid, "silence")
        row = store.list_applications(conn)[0]
        assert row["response_kind"] == "silence"
        assert row["first_response_at"] is None
        assert store.channel_funnel(conn)[0]["responded"] == 0


def test_channel_funnel_counts_only_applications_actually_sent(tmp_path):
    # A 'prepared' application was never sent. Counting it as sent understates
    # every conversion rate and could kill a channel that is actually working.
    with store.session(tmp_path / "t.db") as conn:
        store.record_application(conn, company="A", role="R",
                                 channel="referral", outcome="prepared")
        store.record_application(conn, company="B", role="R",
                                 channel="referral", outcome="applied")
        rows = {r["channel"]: r for r in store.channel_funnel(conn)}
        assert rows["referral"]["sent"] == 1


def test_channel_funnel_labels_a_missing_channel_unknown(tmp_path):
    with store.session(tmp_path / "t.db") as conn:
        store.record_application(conn, company="A", role="R", outcome="applied")
        assert store.channel_funnel(conn)[0]["channel"] == "unknown"


def test_response_latency_buckets_are_derived_from_timestamps(tmp_path):
    # Under an hour is an ATS form-answer knockout, days means a human read it,
    # and no response at all is queue filtering.
    with store.session(tmp_path / "t.db") as conn:
        store.record_application(conn, company="Knock", role="R",
                                 channel="cold_apply", outcome="rejected",
                                 applied_at="2026-09-20T09:00:00+00:00",
                                 first_response_at="2026-09-20T09:12:00+00:00")
        store.record_application(conn, company="Human", role="R",
                                 channel="referral", outcome="screen",
                                 applied_at="2026-09-01T09:00:00+00:00",
                                 first_response_at="2026-09-04T18:00:00+00:00")
        store.record_application(conn, company="Ghost", role="R",
                                 channel="cold_apply", outcome="applied",
                                 applied_at="2026-09-01T09:00:00+00:00")
        counts = {r["bucket"]: r["n"] for r in
                  store.response_latency_buckets(conn)}
        assert counts == {"knockout": 1, "human": 1, "silence": 1}


def test_response_latency_ignores_never_sent_applications(tmp_path):
    # 'prepared' means a PDF exists and nothing was sent. Reading that as
    # silence would invent ghosting that never happened.
    with store.session(tmp_path / "t.db") as conn:
        store.record_application(conn, company="Draft", role="R",
                                 channel="referral")
        assert store.response_latency_buckets(conn) == []


def test_set_response_accepts_an_explicit_timestamp(tmp_path):
    with store.session(tmp_path / "t.db") as conn:
        aid = store.record_application(conn, company="A", role="R",
                                       channel="referral", outcome="applied",
                                       applied_at="2026-09-20T09:00:00+00:00")
        store.set_response(conn, aid, "knockout", "2026-09-20T09:30:00+00:00")
        row = store.list_applications(conn)[0]
        assert row["first_response_at"] == "2026-09-20T09:30:00+00:00"
        assert [r["bucket"] for r in store.response_latency_buckets(conn)] == \
               ["knockout"]
