"""The jf.py command surface, driven through main() with stubs.

Covers the argument wiring, exit codes and persistence that the pipeline tests
skip by calling tailor.run() directly.
"""
import json
from pathlib import Path

import pytest

import jf
from jobfinder import compiler, config, guards, latex, llm, notify, store

from .pdfbuild import write_pdf
from .test_pipeline_stub import CANNED_KEYWORDS, JD, make_tailored


@pytest.fixture
def cli(monkeypatch, tmp_path, master_tex):
    """Isolated DB, isolated output dir, stubbed LLM and compiler."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-stub")

    master = tmp_path / "master.tex"
    master.write_text(master_tex, encoding="utf-8")

    jd = tmp_path / "jd.txt"
    jd.write_text(JD, encoding="utf-8")

    state = {"tailored": make_tailored(master_tex),
             "metadata": {"keywords": CANNED_KEYWORDS,
                          "subject": "SDE | Java | Python | AWS",
                          "changes_summary": "Reframed toward backend."}}

    def fake_call(system_prompt, user_prompt, **kwargs):
        llm.last_usage = llm.Usage("stub", "stub", 100, 50)
        if "ATS keyword extraction" in system_prompt:
            return json.dumps(state["metadata"])
        return state["tailored"]

    monkeypatch.setattr(llm, "call_llm", fake_call)
    monkeypatch.setattr(compiler, "find_engine",
                        lambda: compiler.Engine("stub", "stub", False))
    monkeypatch.setattr(
        compiler, "compile_tex",
        lambda tex, out, base, engine=None: write_pdf(
            Path(out) / f"{base}.pdf", latex.tex_to_text(tex)))
    monkeypatch.setattr(compiler, "master_page_count",
                        lambda m, engine=None: 1)

    return {"master": str(master), "jd": str(jd),
            "out": str(tmp_path / "out"), "state": state, "tmp": tmp_path}


def base_args(cli, *extra):
    return ["tailor", "--resume", cli["master"], "--jd", cli["jd"],
            "--output", cli["out"], "--company", "Amazon",
            "--role", "Software Development Engineer", *extra]


class TestTailorCommand:
    def test_exit_zero_and_artifacts(self, cli):
        assert jf.main(base_args(cli)) == 0
        out = Path(cli["out"])
        assert len(list(out.glob("attempt-*/*.pdf"))) == 1
        assert len(list(out.glob("attempt-*/*.tex"))) == 1
        assert len(list(out.glob("attempt-*/*_metadata.json"))) == 1

    def test_summary_card_is_printed(self, cli, capsys):
        jf.main(base_args(cli))
        printed = capsys.readouterr().out
        assert "RESUME PIPELINE COMPLETE" in printed
        assert "Morgan Example - Resume (Amazon)" in printed
        assert "ATS score" in printed
        # The card prints guards.IN_WORDS, not the slug: this line is read by a
        # person, and "[PASS] fabrication" was the identifier leaking out.
        assert f"[PASS] {guards.IN_WORDS['fabrication']}" in printed

    def test_records_the_application(self, cli):
        jf.main(base_args(cli))
        with store.session(config.DB_PATH) as conn:
            rows = store.list_applications(conn)
        assert len(rows) == 1
        assert rows[0]["company"] == "Amazon"
        assert rows[0]["outcome"] == "prepared"
        assert rows[0]["page_count"] == 1
        assert rows[0]["ats_coverage"] > 0

    def test_fabrication_returns_exit_code_two(self, cli, capsys):
        cli["state"]["tailored"] = cli["state"]["tailored"].replace(
            "Java, Python, JavaScript", "Java, Python, JavaScript, Kubernetes")
        assert jf.main(base_args(cli)) == 2
        assert "ABORTED" in capsys.readouterr().out

    def test_blocked_run_is_not_recorded(self, cli):
        cli["state"]["tailored"] = cli["state"]["tailored"].replace(
            "Java, Python, JavaScript", "Java, Python, JavaScript, Kubernetes")
        jf.main(base_args(cli))
        with store.session(config.DB_PATH) as conn:
            assert store.list_applications(conn) == []

    def test_allow_new_claims_succeeds(self, cli):
        cli["state"]["tailored"] = cli["state"]["tailored"].replace(
            "Java, Python, JavaScript", "Java, Python, JavaScript, Kubernetes")
        assert jf.main(base_args(cli, "--allow-new-claims")) == 0

    def test_skip_compile_produces_no_pdf(self, cli):
        assert jf.main(base_args(cli, "--skip-compile")) == 0
        assert list(Path(cli["out"]).glob("attempt-*/*.pdf")) == []
        assert list(Path(cli["out"]).glob("attempt-*/*.tex"))

    def test_missing_jd_file_exits_one(self, cli, capsys):
        code = jf.main(["tailor", "--resume", cli["master"],
                        "--jd", str(cli["tmp"] / "nope.txt"),
                        "--company", "X", "--role", "Y"])
        assert code == 1
        assert "ERROR" in capsys.readouterr().out

    def test_compile_error_returns_exit_code_three(self, cli, monkeypatch,
                                                   capsys):
        def boom(tex, out, base, engine=None):
            raise compiler.CompileError(
                "no PDF", log_tail="! Undefined control sequence.")
        monkeypatch.setattr(compiler, "compile_tex", boom)
        assert jf.main(base_args(cli)) == 3
        printed = capsys.readouterr().out
        assert "COMPILE FAILED" in printed
        assert "Undefined control sequence" in printed


class TestPipelineCommand:
    def test_empty_pipeline_is_not_an_error(self, cli, capsys):
        assert jf.main(["pipeline"]) == 0
        assert "no applications" in capsys.readouterr().out

    def test_lists_after_a_tailor(self, cli, capsys):
        jf.main(base_args(cli))
        assert jf.main(["pipeline"]) == 0
        printed = capsys.readouterr().out
        assert "Applications" in printed
        assert "Amazon" in printed

    def test_set_outcome(self, cli):
        jf.main(base_args(cli))
        with store.session(config.DB_PATH) as conn:
            app_id = store.list_applications(conn)[0]["id"]
        assert jf.main(["pipeline", "--set-outcome", str(app_id),
                        "interview"]) == 0
        with store.session(config.DB_PATH) as conn:
            assert store.list_applications(conn)[0]["outcome"] == "interview"

    def test_keyword_report(self, cli, capsys):
        jf.main(base_args(cli))
        capsys.readouterr()
        assert jf.main(["pipeline", "--keywords", "--resume",
                        cli["master"]]) == 0
        printed = capsys.readouterr().out
        assert "target market" in printed
        assert "java" in printed.lower()
        assert "ON CV" in printed


class TestApplyCommand:
    # The normal apply cases use a complete stored description. The thin-JD
    # case below supplies its own description and stubs the refetch separately.
    STORED_JD = JD + (
        "\nTake ownership of backend services from design through production. "
        "Participate in code reviews and work with product managers on priorities. "
        "Write tests, monitor production behavior, and document changes for the team."
    )

    def _store_job(self, description=STORED_JD):
        from jobfinder.discover.base import JobPosting
        with store.session(config.DB_PATH) as conn:
            job_id, _ = store.upsert_job(conn, JobPosting(
                source="test", company="Amazon",
                title="Software Development Engineer",
                location="Bengaluru", url="https://example.com/j",
                description=description))
        return job_id

    def test_applies_a_stored_job(self, cli, capsys):
        job_id = self._store_job()
        code = jf.main(["apply", str(job_id), "--resume", cli["master"],
                        "--output", cli["out"]])
        assert code == 0
        printed = capsys.readouterr().out
        assert "RESUME PIPELINE COMPLETE" in printed
        assert "https://example.com/j" in printed

    def test_links_the_application_to_the_job(self, cli):
        job_id = self._store_job()
        jf.main(["apply", str(job_id), "--resume", cli["master"],
                 "--output", cli["out"]])
        with store.session(config.DB_PATH) as conn:
            assert store.list_applications(conn)[0]["job_id"] == job_id

    def test_mark_applied_sets_both_states(self, cli):
        job_id = self._store_job()
        jf.main(["apply", str(job_id), "--resume", cli["master"],
                 "--output", cli["out"], "--mark-applied"])
        with store.session(config.DB_PATH) as conn:
            assert store.list_applications(conn)[0]["outcome"] == "applied"
            assert store.get_job(conn, job_id)["status"] == "applied"

    def test_unknown_job_id_exits_one(self, cli, capsys):
        assert jf.main(["apply", "999", "--resume", cli["master"]]) == 1
        assert "No job with id 999" in capsys.readouterr().out

    def test_thin_description_gives_actionable_guidance(self, cli, capsys,
                                                        monkeypatch):
        monkeypatch.setattr("jobfinder.discover.manual.jd_from_url",
                            lambda url: (_ for _ in ()).throw(
                                ValueError("client-side render")))
        job_id = self._store_job(description="too short")
        assert jf.main(["apply", str(job_id), "--resume", cli["master"]]) == 1
        printed = capsys.readouterr().out
        assert "Not enough job description" in printed
        assert "jf.py tailor" in printed

    def test_role_override(self, cli):
        job_id = self._store_job()
        jf.main(["apply", str(job_id), "--resume", cli["master"],
                 "--output", cli["out"], "--role", "Backend Engineer"])
        with store.session(config.DB_PATH) as conn:
            assert store.list_applications(conn)[0]["role"] == \
                   "Backend Engineer"


class TestBatchCommand:
    def test_from_a_jobs_file(self, cli, capsys):
        jobs = cli["tmp"] / "jobs.json"
        jobs.write_text(json.dumps([
            {"company": "Amazon", "role": "SDE", "jd": cli["jd"]},
            {"company": "Target", "role": "Engineer", "jd": cli["jd"]},
        ]), encoding="utf-8")
        assert jf.main(["batch", "--jobs", str(jobs), "--resume",
                        cli["master"], "--output", cli["out"]]) == 0
        printed = capsys.readouterr().out
        assert "BATCH SUMMARY" in printed
        assert "Amazon" in printed and "Target" in printed
        with store.session(config.DB_PATH) as conn:
            assert len(store.list_applications(conn)) == 2

    def test_one_failure_does_not_stop_the_run(self, cli, capsys):
        jobs = cli["tmp"] / "jobs.json"
        jobs.write_text(json.dumps([
            {"company": "Broken", "role": "X", "jd": "/nonexistent/path.txt"},
            {"company": "Amazon", "role": "SDE", "jd": cli["jd"]},
        ]), encoding="utf-8")
        assert jf.main(["batch", "--jobs", str(jobs), "--resume",
                        cli["master"], "--output", cli["out"]]) == 0
        assert "FAILED" in capsys.readouterr().out
        with store.session(config.DB_PATH) as conn:
            assert len(store.list_applications(conn)) == 1

    def test_inline_jd_text_in_the_jobs_file(self, cli):
        jobs = cli["tmp"] / "jobs.json"
        jobs.write_text(json.dumps([
            {"company": "Acme", "role": "Engineer", "jd_text": JD}]),
            encoding="utf-8")
        assert jf.main(["batch", "--jobs", str(jobs), "--resume",
                        cli["master"], "--output", cli["out"]]) == 0

    def test_requires_jobs_or_top(self, cli, capsys):
        assert jf.main(["batch", "--resume", cli["master"]]) == 1
        assert "--jobs" in capsys.readouterr().out


def _fixture_jobs():
    from jobfinder.discover.base import JobPosting
    return [
        JobPosting(source="greenhouse:acme", company="Acme",
                   title="Software Engineer, Backend",
                   location="Bengaluru, India", url="https://x/1",
                   description="Java, AWS, REST APIs. New grads welcome."),
        JobPosting(source="greenhouse:acme", company="Acme",
                   title="Staff Engineer", location="Remote",
                   url="https://x/2", description="10+ years required."),
    ]


class TestFindAndBoards:
    @pytest.mark.usefixtures("unconfigured_discovery")
    def test_find_with_no_sources_configured(self, cli, capsys):
        assert jf.main(["find", "--resume", cli["master"]]) == 0
        printed = capsys.readouterr().out
        assert "no boards configured" in printed
        assert "adzuna skipped" in printed

    @pytest.mark.usefixtures("unconfigured_discovery")
    def test_find_scores_and_stores(self, cli, monkeypatch):
        from jobfinder.discover import ats_boards
        monkeypatch.setattr(config, "GREENHOUSE_BOARDS", ["acme"])
        monkeypatch.setattr(ats_boards, "greenhouse",
                            lambda token, company=None: _fixture_jobs())
        shown = []
        monkeypatch.setattr(jf.report, "table", lambda rows, columns: shown.extend(rows))
        assert jf.main(["find", "--resume", cli["master"],
                        "--min-score", "0"]) == 0
        assert [row["title"] for row in shown] == ["Software Engineer, Backend"]
        assert shown[0]["score"] != "0"
        with store.session(config.DB_PATH) as conn:
            assert len(store.list_jobs(conn)) == 2

    def test_eligible_uses_role_preferences_before_limit(self, cli, capsys):
        from jobfinder.discover.base import JobPosting

        with store.session(config.DB_PATH) as conn:
            for score, title in [
                (95, "Software Engineer in Test"),
                (90, "Civil Engineer I"),
                (65, "SDE-1"),
            ]:
                job_id, _ = store.upsert_job(conn, JobPosting(
                    "manual", "Example", title, "Bengaluru, India", fit_score=score,
                ))
                store.set_eligibility(conn, job_id, "eligible", ["No minimum experience"])
        assert jf.main(["eligible", "--limit", "1"]) == 0
        printed = capsys.readouterr().out
        assert "SDE-1" in printed
        assert "Software Engineer in Test" not in printed and "Civil Engineer I" not in printed

    @pytest.mark.usefixtures("unconfigured_discovery")
    def test_find_is_idempotent(self, cli, monkeypatch):
        from jobfinder.discover import ats_boards
        monkeypatch.setattr(config, "GREENHOUSE_BOARDS", ["acme"])
        monkeypatch.setattr(ats_boards, "greenhouse",
                            lambda token, company=None: _fixture_jobs())
        jf.main(["find", "--resume", cli["master"], "--min-score", "0"])
        jf.main(["find", "--resume", cli["master"], "--min-score", "0"])
        with store.session(config.DB_PATH) as conn:
            assert len(store.list_jobs(conn)) == 2, "second run duplicated rows"

    def test_boards_with_nothing_configured_exits_one(self, monkeypatch,
                                                      capsys):
        monkeypatch.setattr(config, "GREENHOUSE_BOARDS", [])
        monkeypatch.setattr(config, "LEVER_BOARDS", [])
        monkeypatch.setattr(config, "ASHBY_BOARDS", [])
        assert jf.main(["boards"]) == 1
        assert "No boards configured" in capsys.readouterr().out

    def test_boards_probe_reports_a_dead_token(self, monkeypatch, capsys):
        from jobfinder.discover import ats_boards
        monkeypatch.setattr(ats_boards, "fetch",
                            lambda url, timeout=None: "<html>404</html>")
        assert jf.main(["boards", "--kind", "greenhouse",
                        "--token", "nope"]) == 0
        assert "FAIL" in capsys.readouterr().out


class TestDailyCommand:
    """`jf daily` — the unattended morning run.

    The sweep is stubbed at run_sources, which is the whole fetch layer: that
    keeps scoring, dedup, upsert, the gate and the persistence path real while
    the autouse socket fixture stays satisfied.
    """

    @staticmethod
    def _sources(monkeypatch, postings=None, notes=None):
        found = list(postings if postings is not None else _fixture_jobs())
        monkeypatch.setattr(
            jf, "run_sources",
            lambda profile, cfg, verbose=True: (found, list(notes or [])))

    @staticmethod
    def _telegram(monkeypatch, ok=True):
        """A configured bot whose send() reports `ok`. notify.send never raises
        by contract, so a failure is a False return, not an exception."""
        monkeypatch.setattr(notify, "configured", lambda cfg: True)
        monkeypatch.setattr(notify, "send", lambda text, cfg: ok)

    @staticmethod
    def _state(cli):
        return cli["tmp"] / "daily_state.json"

    def test_no_sources_configured_exits_zero_and_says_so(self, cli, monkeypatch,
                                                          capsys):
        """Nothing configured is a quiet morning, not a failure. 0 eligible is
        the normal case here — Visa India had 1 of 45 — so it has to read as a
        calm report or it trains him to ignore the message."""
        self._sources(monkeypatch, postings=[],
                      notes=["greenhouse: no boards configured"])
        assert jf.main(["daily", "--resume", cli["master"]]) == 0
        printed = capsys.readouterr().out
        assert "no boards configured" in printed
        assert "0 new matches, 0 need a look" in printed
        assert "the boards were quiet" in printed
        assert "FAIL" not in printed and "Traceback" not in printed

    def test_scan_gate_and_persist_all_happen(self, cli, monkeypatch, capsys):
        self._sources(monkeypatch)
        assert jf.main(["daily", "--resume", cli["master"]]) == 0
        with store.session(config.DB_PATH) as conn:
            assert len(store.list_jobs(conn)) == 2
            assert len(store.list_by_eligibility(conn, "eligible")) == 1
            assert len(store.list_by_eligibility(conn, "rejected")) == 1
        printed = capsys.readouterr().out
        assert "Acme - Software Engineer, Backend" in printed
        assert "Staff Engineer" not in printed
        assert "(not sent — add --send)" in printed

    def test_discovery_keeps_broad_board_rows_out_of_personal_tracker(
            self, cli, monkeypatch, capsys):
        from jobfinder.discover.base import JobPosting

        board_only = JobPosting(
            "atlassian", "Atlassian", "Senior Quality Engineer",
            location="Sydney, Australia", url="https://atlassian.com/apply/2",
            board_posting_id="2", catalog_only=True, description="Testing at scale.",
            employment_type="Full-time", workplace_type="Hybrid",
        )
        self._sources(monkeypatch, postings=[_fixture_jobs()[0], board_only])
        assert jf.main(["daily", "--resume", cli["master"]]) == 0
        printed = capsys.readouterr().out
        assert board_only.title not in printed
        with store.session(config.DB_PATH) as conn:
            assert len(store.list_jobs(conn)) == 1
            listings = conn.execute("SELECT * FROM market_catalog ORDER BY title").fetchall()
        assert [row["title"] for row in listings] == [
            "Senior Quality Engineer", "Software Engineer, Backend"]
        assert listings[0]["description"] == board_only.description
        assert listings[0]["employment_type"] == "Full-time"
        assert listings[0]["workplace_type"] == "Hybrid"
        assert not listings[1]["description"]

    def test_without_send_the_watermark_is_untouched(self, cli, monkeypatch):
        """A dry run at 10pm must not eat tomorrow's alert."""
        self._sources(monkeypatch)
        assert jf.main(["daily", "--resume", cli["master"]]) == 0
        assert not self._state(cli).exists()

    def test_since_suppresses_a_repeat(self, cli, monkeypatch, capsys):
        """The point of the whole exercise: a digest that re-lists the same rows
        every morning gets ignored, and then it fails on the day that matters."""
        self._sources(monkeypatch)
        self._telegram(monkeypatch, ok=True)

        assert jf.main(["daily", "--resume", cli["master"], "--send"]) == 0
        first = capsys.readouterr().out
        assert "Software Engineer, Backend" in first
        assert "1 eligible" in first
        assert self._state(cli).exists()

        assert jf.main(["daily", "--resume", cli["master"], "--send"]) == 0
        second = capsys.readouterr().out
        assert "0 new matches, 0 need a look" in second
        assert "Software Engineer, Backend" not in second
        # Still eligible in the database — suppressed from the brief, not
        # dropped from the tool.
        with store.session(config.DB_PATH) as conn:
            assert len(store.list_by_eligibility(conn, "eligible")) == 1

    def test_send_failure_exits_one_without_losing_the_scan(self, cli,
                                                            monkeypatch,
                                                            capsys):
        self._sources(monkeypatch)
        self._telegram(monkeypatch, ok=False)

        assert jf.main(["daily", "--resume", cli["master"], "--send"]) == 1
        printed = capsys.readouterr().out
        assert "SEND FAILED" in printed
        assert "scan ok" in printed
        # The scan's verdicts are persisted before anything is sent.
        with store.session(config.DB_PATH) as conn:
            assert len(store.list_by_eligibility(conn, "eligible")) == 1
        # And the watermark did not move, so the undelivered req is still news.
        assert not self._state(cli).exists()

    def test_an_undelivered_requisition_is_retried_next_run(self, cli,
                                                            monkeypatch,
                                                            capsys):
        self._sources(monkeypatch)
        self._telegram(monkeypatch, ok=False)
        assert jf.main(["daily", "--resume", cli["master"], "--send"]) == 1
        capsys.readouterr()

        self._telegram(monkeypatch, ok=True)
        assert jf.main(["daily", "--resume", cli["master"], "--send"]) == 0
        printed = capsys.readouterr().out
        assert "Software Engineer, Backend" in printed, \
            "a req that never reached the phone must appear in the next brief"

    def test_missing_telegram_config_exits_one(self, cli, monkeypatch, capsys):
        self._sources(monkeypatch)
        monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "")
        monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "")
        assert jf.main(["daily", "--resume", cli["master"], "--send"]) == 1
        printed = capsys.readouterr().out
        assert "TELEGRAM_BOT_TOKEN" in printed
        assert "BotFather" in printed

    def test_a_dead_sweep_is_a_line_not_a_traceback(self, cli, monkeypatch,
                                                    capsys):
        """Task Scheduler's history is not a place to read a stack trace, and
        yesterday's verdicts are still worth briefing on."""
        def boom(profile, cfg, verbose=True):
            raise RuntimeError("every source timed out")
        monkeypatch.setattr(jf, "run_sources", boom)

        code = jf.main(["daily", "--resume", cli["master"]])
        printed = capsys.readouterr().out
        assert code == 1
        assert "SCAN FAILED" in printed
        assert "every source timed out" in printed
        assert "Traceback" not in printed
        assert "RoleTrail" in printed, "the brief must still be produced"

    def test_a_corrupt_watermark_reads_as_never_delivered(self, cli,
                                                          monkeypatch, capsys):
        """Erring this way costs one over-full digest. Erring the other way
        costs a requisition."""
        self._state(cli).write_text("{not json", encoding="utf-8")
        self._sources(monkeypatch)
        assert jf.main(["daily", "--resume", cli["master"]]) == 0
        assert "1 eligible" in capsys.readouterr().out

    def test_appends_a_timestamped_line_to_the_log(self, cli, monkeypatch):
        self._sources(monkeypatch)
        jf.main(["daily", "--resume", cli["master"]])
        jf.main(["daily", "--resume", cli["master"]])
        lines = (cli["tmp"] / "daily.log").read_text(
            encoding="utf-8").strip().splitlines()
        assert len(lines) == 2
        assert lines[0].startswith("20")            # ISO-8601 stamp
        assert "scan=ok" in lines[0]
        assert "send=skipped" in lines[0]
        assert "exit=0" in lines[0]

    def test_no_classify_skips_the_classifier(self, cli, monkeypatch, capsys):
        def refuse(*args, **kwargs):
            raise AssertionError("the classifier must not run")
        self._sources(monkeypatch)
        monkeypatch.setattr(llm, "call_llm", refuse)
        assert jf.main(["daily", "--resume", cli["master"],
                        "--no-classify"]) == 0


class TestDoctorCommand:
    def test_reports_and_returns_nonzero_when_blocked(self, cli, monkeypatch,
                                                      capsys):
        monkeypatch.setattr(compiler, "find_engine", lambda: None)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv("ICA_API_KEY", raising=False)
        monkeypatch.setattr(config, "DEFAULT_PROVIDER", "anthropic")
        code = jf.main(["doctor", "--resume", cli["master"]])
        printed = capsys.readouterr().out
        assert "ENVIRONMENT CHECK" in printed
        assert "need attention" in printed
        assert code == 1

    def test_lists_the_master_sections(self, cli, capsys):
        jf.main(["doctor", "--resume", cli["master"]])
        printed = capsys.readouterr().out
        assert "Technical Skills" in printed
        assert "Experience" in printed

    def test_ping_catches_a_rejected_credential(self, cli, monkeypatch, capsys):
        """check_key() only proves a key is present. ICA developer keys expire,
        so a setup that worked last month fails with the wiring intact."""
        monkeypatch.setattr(config, "DEFAULT_PROVIDER", "anthropic")

        def reject(*args, **kwargs):
            raise llm.LLMError('HTTP 401\n{"error":"Developer API key has '
                               'expired"}\nregenerate the key')

        monkeypatch.setattr(llm, "call_llm", reject)
        code = jf.main(["doctor", "--resume", cli["master"], "--ping"])
        printed = capsys.readouterr().out
        assert "expired" in printed
        assert "regenerate" in printed
        assert code == 1

    def test_ping_passes_on_a_working_credential(self, cli, monkeypatch,
                                                capsys):
        monkeypatch.setattr(config, "DEFAULT_PROVIDER", "anthropic")
        monkeypatch.setattr(llm, "call_llm", lambda *a, **k: "OK")
        jf.main(["doctor", "--resume", cli["master"], "--ping"])
        assert "credential works" in capsys.readouterr().out


# ── regate ───────────────────────────────────────────────────────────────────
def _seed(conn, **fields):
    """A stored job, inserted the way a sweep would leave it."""
    from jobfinder.discover.base import JobPosting
    posting = JobPosting(**{"source": "greenhouse:acme", "company": "Acme",
                            "location": "Bengaluru, India", "url": "",
                            **fields})
    job_id, _ = store.upsert_job(conn, posting)
    return job_id


class TestRegateCommand:
    """Stored verdicts do not follow a rule change. This project changed the
    gate's rules four times in one week and each time the database kept showing
    the old verdicts until a hand-written script re-ran the gate."""

    AMAZON_SDE_II = ("- Bachelor's degree in computer science or equivalent\n"
                     "- 5+ years of non-internship professional software "
                     "development experience")

    @pytest.mark.parametrize("known_start, expected", [(True, "rejected"), (False, "needs_eyeball")])
    def test_a_stale_eligible_verdict_is_corrected(self, cli, capsys, monkeypatch,
                                                  known_start, expected):
        start = jf.date.today().isoformat() if known_start else ""
        monkeypatch.setitem(config.ELIGIBILITY, "years_experience_start", start)
        with store.session(config.DB_PATH) as conn:
            job = _seed(conn, source="amazon", title="Software Development Engineer II",
                        description=self.AMAZON_SDE_II)
            # What the old "or equivalent" bug wrote.
            store.set_eligibility(conn, job, "eligible",
                                  ["degree-substitutable: a degree satisfies "
                                   "the 5-year alternative"])

        assert jf.main(["regate", "--resume", cli["master"]]) == 0

        with store.session(config.DB_PATH) as conn:
            row = store.get_job(conn, job)
        assert row["eligibility"] == expected
        assert "No longer eligible" in capsys.readouterr().out

    def test_an_unchanged_verdict_keeps_its_stamp(self, cli):
        """newly_eligible reads assessed_at to decide what is news. Re-stamping
        an unchanged verdict would re-alert every eligible row next morning."""
        with store.session(config.DB_PATH) as conn:
            job = _seed(conn, title="Software Engineer",
                        description="0-2 years of experience")
            store.set_eligibility(conn, job, "eligible", ["old wording"])
            conn.execute("UPDATE jobs SET assessed_at = ? WHERE id = ?",
                         ("2026-01-01T00:00:00+00:00", job))

        assert jf.main(["regate", "--resume", cli["master"]]) == 0

        with store.session(config.DB_PATH) as conn:
            row = store.get_job(conn, job)
        assert row["eligibility"] == "eligible"
        assert row["assessed_at"] == "2026-01-01T00:00:00+00:00"
        # ...but the explanation IS refreshed.
        assert "old wording" not in row["eligibility_reasons"]

    def test_it_makes_no_network_call_by_default(self, cli):
        """Offline by default. conftest blocks sockets, so any fetch would
        raise here; a clean exit proves none was attempted."""
        with store.session(config.DB_PATH) as conn:
            _seed(conn, title="Software Engineer", url="https://x/needs-jd",
                  description="")
        assert jf.main(["regate", "--resume", cli["master"]]) == 0

    def test_an_empty_database_says_so(self, cli, capsys):
        assert jf.main(["regate", "--resume", cli["master"]]) == 0
        assert "nothing stored" in capsys.readouterr().out


class TestClassifierCircuitBreaker:
    """check_key only proves a key is present. A present key the gateway does
    not recognise fails every call - one sweep made one failing request per
    candidate to learn what the first one already said."""

    def test_stops_calling_after_the_first_credential_failure(self, cli,
                                                             monkeypatch):
        calls = []

        def unknown_key(*args, **kwargs):
            calls.append(1)
            raise llm.LLMError('401 {"error":"Unknown icaKey"}')

        monkeypatch.setattr(llm, "call_llm", unknown_key)
        classify, _ = jf._build_classifier()
        for _ in range(5):
            with pytest.raises(llm.LLMError):
                classify("a requirements block")
        assert len(calls) == 1
        assert classify.tripped

    def test_a_non_credential_failure_does_not_trip_it(self, cli, monkeypatch):
        """A timeout is transient. Tripping on it would disable classification
        for the rest of the run over one slow response."""
        calls = []

        def flaky(*args, **kwargs):
            calls.append(1)
            raise llm.LLMError("upstream timed out")

        monkeypatch.setattr(llm, "call_llm", flaky)
        classify, _ = jf._build_classifier()
        for _ in range(3):
            with pytest.raises(llm.LLMError):
                classify("a requirements block")
        assert len(calls) == 3
        assert not classify.tripped
