"""The local web UI.

The point of these tests is the contract in web.py's docstring: every route
calls the same functions the CLI does, so the UI cannot drift from the CLI. If a
route reimplements pipeline logic, that is the bug to catch.
"""
import json
import time

import pytest

from jobfinder import compiler, config, latex, llm, store
from jobfinder.discover.base import JobPosting

from .pdfbuild import write_pdf
from .test_pipeline_stub import CANNED_KEYWORDS, JD, make_tailored

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

# Stored descriptions under 400 chars trigger a re-fetch from the posting URL,
# which is real network access. Padded so the stored copy is used as-is.
STORED_JD = JD + (
    "\nAdditional details: you will own services end to end, participate in "
    "on-call rotation, review code from peers, and work with product managers "
    "to scope work. We value clear written communication and a bias toward "
    "shipping. Interview loop is a screen, a coding round and a design round.\n")


@pytest.fixture
def client(monkeypatch, tmp_path, master_tex):
    """Isolated DB and master, stubbed LLM and compiler."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "web.db")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "DEFAULT_OUTPUT", str(tmp_path / "out"))
    master = tmp_path / "master.tex"
    master.write_text(master_tex, encoding="utf-8")
    monkeypatch.setattr(config, "DEFAULT_MASTER_TEX", str(master))
    # Pin the provider as well as the key. config.DEFAULT_PROVIDER comes from
    # JF_PROVIDER, which is set in the gitignored .env - so on the dev machine it
    # is "ica" and on a clean checkout it falls back to "anthropic". Stubbing
    # only ICA_API_KEY made this suite pass here and fail for anyone who cloned
    # the repo, which is the worst shape a test failure can take. test_cli.py
    # already pins it this way.
    monkeypatch.setattr(config, "DEFAULT_PROVIDER", "ica")
    monkeypatch.setenv("ICA_API_KEY", "stub-key")
    monkeypatch.setitem(config.PROVIDERS["ica"], "base_url", "https://gateway.example.test/v1")

    state = {"tailored": make_tailored(master_tex)}

    def fake_call(system_prompt, user_prompt, **kwargs):
        llm.last_usage = llm.Usage("stub", "stub", 10, 5)
        if "ATS keyword extraction" in system_prompt:
            return json.dumps({"keywords": CANNED_KEYWORDS,
                               "subject": "SDE | Java | Python",
                               "changes_summary": "Reframed."})
        return state["tailored"]

    monkeypatch.setattr(llm, "call_llm", fake_call)
    monkeypatch.setattr(compiler, "find_engine",
                        lambda: compiler.Engine("stub", "stub", False))
    monkeypatch.setattr(
        compiler, "compile_tex",
        lambda tex, out, base, engine=None: write_pdf(
            f"{out}/{base}.pdf", latex.tex_to_text(tex)))
    monkeypatch.setattr(compiler, "master_page_count",
                        lambda m, engine=None: 1)

    import jobfinder.web as web_module
    web_module._TASKS.clear()
    return {"http": TestClient(web_module.app, base_url="http://127.0.0.1:8765"), "state": state,
            "tmp": tmp_path, "module": web_module}


def test_browser_status_page_is_available_without_credentials(client):
    response = client["http"].get("/status")
    assert response.status_code == 200
    assert 'id="site-nav"' in response.text
    assert "/api/health" in response.text and "/api/status" not in response.text
    assert 'href="/settings/connections"' in response.text


def seed_job(description=STORED_JD, **kw):
    assert len(description) >= 400 or description == "short", \
        "a short description makes the route re-fetch over the network"
    fields = dict(source="ashby:openai", company="OpenAI",
                  title="Applied AI Engineer", location="Delhi, India",
                  url="https://example.com/job", description=description,
                  fit_score=80.0, fit_reasons=["title matches target"])
    fields.update(kw)
    with store.session(config.DB_PATH) as conn:
        job_id, _ = store.upsert_job(conn, JobPosting(**fields))
    return job_id


def wait_for(client, name):
    """Poll a background task until it settles."""
    for _ in range(300):
        task = client["http"].get(f"/api/task/{name}").json()
        if task.get("state") not in ("running", "idle"):
            return task
        time.sleep(0.05)
    raise AssertionError(f"{name} task never finished")


def test_gate_filters_saved_verdicts_before_limit(client, monkeypatch):
    monkeypatch.setattr(config, "ROOT", client["tmp"])
    preferences = client["tmp"] / "private" / "search-profile.json"
    preferences.parent.mkdir()
    preferences.write_text('{"target_titles": ["Data Analyst"]}', encoding="utf-8")
    jobs = [
        ("Software Engineer in Test", "eligible", 100),
        ("Software Engineer", "eligible", 95),
        ("Civil Engineer", "needs_eyeball", 90),
        ("Data Analyst II", "eligible", 85),
        ("Data Analyst I", "eligible", 80),
        ("Junior Data Analyst", "needs_eyeball", 75),
        ("QA Engineer", "rejected", 70),
        ("Civil Engineer II", None, 65),
    ]
    for index, (title, bucket, score) in enumerate(jobs):
        job_id = seed_job(title=title, fit_score=score, url=f"https://example.com/jobs/{index}")
        if bucket is not None:
            with store.session(config.DB_PATH) as conn:
                store.set_eligibility(conn, job_id, bucket, ["No minimum experience"])

    response = client["http"].get("/api/gate?limit=1")
    assert response.status_code == 200
    result = response.json()
    assert result["counts"] == {"eligible": 2, "needs_eyeball": 1, "rejected": 1, "ungated": 1}
    assert [row["title"] for row in result["eligible"]] == ["Data Analyst II"]
    assert [row["title"] for row in result["needs_eyeball"]] == ["Junior Data Analyst"]


class TestPage:
    def test_market_import_page_is_registered(self, client):
        response = client["http"].get("/jobs/import")
        assert response.status_code == 200
        assert "/jobs/import/preview" in response.text

    def test_index_is_self_contained_html(self, client):
        response = client["http"].get("/")
        assert response.status_code == 200
        body = response.text
        assert body.startswith("<!doctype html>")
        # No CDN dependency: the tool must work offline.
        assert "http://" not in body.replace("http://127.0.0.1", "")
        assert "<script" in body and "</html>" in body

    def test_every_tab_is_present(self, client):
        body = client["http"].get("/").text
        for tab in ("jobs", "tailor", "pipeline", "market"):
            assert f'data-tab="{tab}"' in body

    def test_overview_links_to_existing_tools(self, client):
        http = client["http"]
        body = http.get("/").text
        for href in ("/workbench#jobs", "/workbench#tailor", "/markets", "/tracker",
                     "/leads", "/leads#import-pack", "/outreach", "/connections",
                     "/api/tracker/export.xlsx", "/api/tracker/export.csv"):
            assert f'href="{href}"' in body
            assert http.get(href.split("#")[0]).status_code == 200
        assert "RoleTrail" in body and "Req Radar" not in body
        assert http.get("/api/brief").json()["summary"]["priorities"] == 0
        workbench = http.get("/workbench").text
        assert "URLSearchParams(location.search)" in workbench
        assert "preselectJob(" in workbench

    @pytest.mark.parametrize("path", ["/api/find", "/api/tailor", "/api/digest/send", "/api/outcome"])
    def test_cross_origin_actions_are_rejected(self, client, path):
        http = client["http"]
        assert http.post(path, headers={"Origin": "https://external.example"}).status_code == 403
        assert http.post(path, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert http.post(path, headers={"Origin": "null"}).status_code == 403
        assert http.get("/api/task/find").json()["state"] == "idle"
        assert http.get("/api/task/tailor").json()["state"] == "idle"


class TestStatus:
    def test_reports_the_same_facts_as_doctor(self, client):
        data = client["http"].get("/api/status").json()
        assert data["engine"] == "stub"
        assert data["provider"] in config.PROVIDERS
        assert data["key_ok"] is True
        assert {"author", "master", "engine_path"}.isdisjoint(data)
        assert data["jobs"] == 0
        assert data["applications"] == 0
        assert data["boards"] == client["http"].get("/api/sources/overview").json()["board_count"]
        assert data["boards"] == len(client["http"].get("/api/coverage").json()["targets"])

    def test_missing_key_is_reported_not_fatal(self, client, monkeypatch):
        monkeypatch.delenv("ICA_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        data = client["http"].get("/api/status").json()
        assert data["key_ok"] is False
        assert data["key_message"]


class TestJobs:
    def test_empty(self, client):
        assert client["http"].get("/api/jobs").json() == []

    def test_returns_scored_jobs_with_reasons(self, client):
        seed_job()
        rows = client["http"].get("/api/jobs?min_score=0").json()
        assert len(rows) == 1
        assert rows[0]["company"] == "OpenAI"
        assert rows[0]["score"] == 80.0
        assert rows[0]["reasons"] == ["title matches target"]
        assert rows[0]["has_description"] is True

    def test_min_score_filter_matches_the_cli(self, client):
        seed_job(fit_score=40.0)
        assert client["http"].get("/api/jobs?min_score=60").json() == []
        assert len(client["http"].get("/api/jobs?min_score=30").json()) == 1


class TestTailorRoute:
    def run(self, client, **form):
        response = client["http"].post("/api/tailor", data=form)
        assert response.status_code == 200, response.text
        return wait_for(client, "tailor")

    def test_pasted_jd_produces_an_application(self, client):
        task = self.run(client, company="Amazon", role="SDE", jd_text=JD)
        assert task["state"] == "done", task.get("error")
        assert task["pages"] == 1
        assert task["coverage"] is not None
        assert task["application_id"]
        with store.session(config.DB_PATH) as conn:
            rows = store.list_applications(conn)
        assert len(rows) == 1 and rows[0]["company"] == "Amazon"

    def test_guard_verdicts_are_returned_for_the_ui(self, client):
        task = self.run(client, company="Amazon", role="SDE", jd_text=JD)
        # Six guards. ats_parse was added alongside ats_text; the UI must show
        # every one, so this list is deliberately exact.
        assert [g["name"] for g in task["guards"]] == [
            "structure", "fabrication", "length", "page_count", "ats_text",
            "ats_parse"]

    def test_tailoring_a_stored_job_links_it(self, client):
        job_id = seed_job()
        task = self.run(client, job_id=job_id)
        assert task["state"] == "done", task.get("error")
        with store.session(config.DB_PATH) as conn:
            assert store.list_applications(conn)[0]["job_id"] == job_id

    def test_oracle_summary_is_replaced_by_structured_detail(self, client, monkeypatch):
        from jobfinder.discover import details

        job_id = seed_job(source="oracle:jpmorgan", description_is_summary=True)
        full_text = STORED_JD + "\nComplete responsibilities from the structured endpoint."

        def detail(self, posting):
            assert posting.source == "oracle:jpmorgan"
            return full_text, "Bengaluru, India"

        monkeypatch.setattr(details.DetailFetcher, "fetch", detail)
        task = self.run(client, job_id=job_id)
        assert task["state"] == "done", task.get("error")
        with store.session() as conn:
            row = store.get_job(conn, job_id)
        assert (row["description_is_summary"], row["description"], row["location"]) == (
            0, full_text, "Bengaluru, India",
        )

    def test_unavailable_structured_detail_does_not_tailor_the_summary(self, client, monkeypatch):
        from jobfinder.discover import details

        job_id = seed_job(source="oracle:jpmorgan", description_is_summary=True)
        monkeypatch.setattr(details.DetailFetcher, "fetch", lambda *_: ("", ""))
        task = self.run(client, job_id=job_id)
        assert task["state"] == "error"
        assert "Only a job summary is available" in task["error"]
        assert not client["http"].get("/api/applications").json()

    @pytest.mark.parametrize("closed, stale, expired", [(True, False, False),
                                                          (False, True, False),
                                                          (False, False, True)])
    def test_closed_stale_and_expired_jobs_stop_before_retrieval(self, client, monkeypatch,
                                                               closed, stale, expired):
        from jobfinder.discover import details

        job_id = seed_job(source_expires_at=10 if expired else None)
        with store.session() as conn:
            if closed:
                store.set_job_status(conn, job_id, "closed")
            elif stale:
                conn.execute("UPDATE jobs SET last_seen='2020-01-01' WHERE id=?", (job_id,))

        def no_fetch(row):
            pytest.fail("An inactive saved opening reached description retrieval")

        monkeypatch.setattr(details, "saved_description", no_fetch)
        task = self.run(client, job_id=job_id)
        assert task["state"] == "error"
        assert ("needs a fresh check" if stale else "past its stated deadline") in task["error"]
        assert not client["http"].get("/api/applications").json()

    def test_himalayas_apply_link_is_not_fetched_for_a_thin_description(self, client, monkeypatch):
        from jobfinder.discover import details

        monkeypatch.setattr(details.DetailFetcher, "fetch",
                            lambda *_: pytest.fail("Fetched apply URL"))
        job_id = seed_job(source="himalayas", description="short")
        task = self.run(client, job_id=job_id)
        assert task["state"] == "error"
        assert "not enough job description" in task["error"].lower()

    def test_blocked_run_reports_the_flagged_claims(self, client):
        """"Blocked by fabrication" with no detail leaves the user nothing to
        act on, so the specific terms must reach the UI."""
        client["state"]["tailored"] = client["state"]["tailored"].replace(
            "Java, Python, JavaScript", "Java, Python, JavaScript, Kubernetes")
        task = self.run(client, company="Amazon", role="SDE", jd_text=JD)
        assert task["state"] == "blocked"
        flagged = [p for g in task["guards"] for p in g["problems"]]
        assert any("Kubernetes" in p for p in flagged)
        assert task["tex"], "the .tex path must be surfaced; nothing is lost"

    def test_allow_new_claims_lets_it_through(self, client):
        client["state"]["tailored"] = client["state"]["tailored"].replace(
            "Java, Python, JavaScript", "Java, Python, JavaScript, Kubernetes")
        task = self.run(client, company="Amazon", role="SDE", jd_text=JD,
                        allow_new_claims=True)
        assert task["state"] == "done", task.get("error")

    def test_skip_compile_produces_no_pdf(self, client):
        task = self.run(client, company="Amazon", role="SDE", jd_text=JD,
                        skip_compile=True)
        assert task["state"] == "done", task.get("error")
        assert task["pdf"] is False

    def test_thin_jd_is_rejected_with_a_reason(self, client):
        task = self.run(client, company="Amazon", role="SDE", jd_text="short")
        assert task["state"] == "error"
        assert "not enough job description" in task["error"].lower()

    def test_unknown_job_id_errors_cleanly(self, client):
        task = self.run(client, job_id=9999)
        assert task["state"] == "error"
        assert "9999" in task["error"]

    def test_concurrent_run_is_refused(self, client):
        client["module"]._set_task("tailor", state="running")
        response = client["http"].post("/api/tailor",
                                       data={"company": "A", "role": "B",
                                             "jd_text": JD})
        assert response.status_code == 409


class TestPipelineRoutes:
    def test_outcome_round_trip(self, client):
        with store.session(config.DB_PATH) as conn:
            app_id = store.record_application(conn, company="X", role="Y",
                                              keywords=["Java"],
                                              ats_coverage=70.0)
        response = client["http"].post("/api/outcome",
                                       data={"application_id": app_id,
                                             "outcome": "interview"})
        assert response.status_code == 200
        rows = client["http"].get("/api/applications").json()
        assert rows[0]["outcome"] == "interview"

    def test_invalid_outcome_is_a_400(self, client):
        with store.session(config.DB_PATH) as conn:
            app_id = store.record_application(conn, company="X", role="Y")
        response = client["http"].post("/api/outcome",
                                       data={"application_id": app_id,
                                             "outcome": "maybe"})
        assert response.status_code == 400

    def test_keyword_market_report(self, client):
        with store.session(config.DB_PATH) as conn:
            store.record_application(conn, company="A", role="r",
                                     keywords=["Java", "Kubernetes"],
                                     ats_coverage=80.0, outcome="interview")
        data = client["http"].get("/api/keywords").json()
        keywords = {k["keyword"]: k for k in data["keywords"]}
        assert keywords["java"]["count"] == 1
        # Java is on the master resume; Kubernetes is not.
        assert keywords["java"]["on_cv"] is True
        assert keywords["kubernetes"]["on_cv"] is False
        assert data["coverage_by_outcome"]

    def test_pdf_download(self, client):
        task = TestTailorRoute().run(client, company="Amazon", role="SDE",
                                     jd_text=JD)
        response = client["http"].get(f"/api/pdf/{task['application_id']}")
        assert response.status_code == 200
        assert response.content.startswith(b"%PDF")

    def test_pdf_404_for_unknown_application(self, client):
        assert client["http"].get("/api/pdf/9999").status_code == 404


class TestFindRoute:
    @pytest.mark.usefixtures("unconfigured_discovery")
    def test_reports_source_notes_when_nothing_configured(self, client):
        assert client["http"].post("/api/find").status_code == 200
        task = wait_for(client, "find")
        assert task["state"] == "done", task.get("error")
        assert any("no boards configured" in n for n in task["notes"])
        assert task["found"] == 0

    def test_scan_scores_assesses_and_records_source_health(self, client, monkeypatch):
        import jf

        posting = JobPosting(source="greenhouse:sample", company="Sample",
                             title="Software Engineer", location="Delhi, India",
                             url="https://example.com/job", description=STORED_JD)
        monkeypatch.setattr(jf, "run_sources", lambda *_: (
            [posting, posting], ["greenhouse:sample: 2 posting(s)", "example failed: Timeout"],
        ))
        response = client["http"].post("/api/find", headers={
            "Origin": str(client["http"].base_url), "Sec-Fetch-Site": "same-origin",
        })
        assert response.status_code == 200
        result = wait_for(client, "find")
        assert (result["state"], result["found"], result["unique"], result["new"]) == (
            "done", 2, 1, 1,
        )
        with store.session() as conn:
            job = conn.execute("SELECT fit_score, eligibility FROM jobs").fetchone()
            scan = conn.execute("SELECT * FROM workbench_runs").fetchone()
        assert job["fit_score"] is not None and job["eligibility"] is not None
        assert (scan["scan_state"], scan["successful"], scan["failures"], scan["mail"]) == (
            "partial", 1, 1, "not run",
        )
        assert client["http"].get("/api/brief").json()["scans"]["latest"]["id"] == scan["id"]

    def test_browser_scan_respects_existing_scheduled_reservation(self, client):
        from jobfinder import workbench

        run_id = workbench.reserve_scan()
        assert run_id
        assert client["http"].post("/api/find").status_code == 409
        assert client["http"].get("/api/task/find").json()["state"] == "idle"


class TestUiCannotDriftFromCli:
    """web.py must call the same functions, not reimplement them."""

    def test_no_duplicated_pipeline_logic(self):
        source = (config.ROOT / "jobfinder" / "web.py").read_text(
            encoding="utf-8")
        # The UI orchestrates; it must not build prompts or run guards itself.
        assert "prompts." not in source
        assert "check_fabrication" not in source
        assert "inject_hypersetup" not in source
        # It must go through the shared entry points.
        assert "tailor.run(" in source
        assert "_sweep(" in source
        assert "store.record_application(" in source


# ── the palette ──────────────────────────────────────────────────────────────
def _srgb_luminance(rgb):
    def channel(value):
        value /= 255
        return value / 12.92 if value <= 0.03928 else (
            ((value + 0.055) / 1.055) ** 2.4)
    red, green, blue = (channel(part) for part in rgb)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _hex_to_rgb(text):
    text = text.lstrip("#")
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def contrast(foreground, background):
    """WCAG 2.1 contrast ratio between two hex colours."""
    high, low = sorted((_srgb_luminance(_hex_to_rgb(foreground)),
                        _srgb_luminance(_hex_to_rgb(background))),
                       reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_contrast_helper_agrees_with_the_published_reference_values():
    """Guard on the guard: a wrong formula would pass every assertion below."""
    assert round(contrast("#000000", "#FFFFFF"), 2) == 21.0
    assert round(contrast("#FFFFFF", "#FFFFFF"), 2) == 1.0
    # W3C's own worked example for #808080 on white.
    assert 3.9 < contrast("#808080", "#FFFFFF") < 4.0


class TestEveryColourPairInTheUiMeetsAa:
    """Measured against the shipped stylesheet, not against a copy of it.

    This exists because the palette has already been corrected twice for this
    exact miss - --muted was #63727F at 4.36 and --pending was #8A6D2F at 4.30,
    both of which look fine and both of which fail AA. The chip tints introduced
    with the plain-language rewrite land at 4.65, which is 0.15 of margin: close
    enough that the next small nudge to a tint would break it silently. So the
    pairs are re-measured from the source on every run rather than recorded as a
    comment that was true once.
    """

    #: (label, foreground token or hex, background token or hex). A name
    #: resolves through the :root block in web.py; a #hex is used literally.
    PAIRS = [
        ("body text",            "--ink",     "--field"),
        ("secondary text",       "--muted",   "--field"),
        ("secondary on surface", "--muted",   "--surface"),
        ("eligible verdict",     "--signal",  "--field"),
        ("a status-bar fault",   "--stop",    "--field"),
        # Chips are plain coloured text on the row, and a row is --field until
        # it is hovered, when it becomes --surface. Both states count.
        ("pass chip",              "--muted",   "--field"),
        ("pass chip, row hover",   "--muted",   "--surface"),
        ("unsure chip",            "--pending", "--field"),
        ("unsure chip, row hover", "--pending", "--surface"),
        ("failed chip",            "--stop",    "--field"),
        ("failed chip, row hover", "--stop",    "--surface"),
    ]

    AA = 4.5

    @staticmethod
    def tokens():
        """Every `--name:#hex` declared in web.py's :root block."""
        import re
        from jobfinder import web
        found = dict(re.findall(r"(--[a-z-]+)\s*:\s*(#[0-9A-Fa-f]{3,6})\s*;",
                                web._PAGE))
        assert found, "no colour tokens found - did :root move or change shape?"
        return found

    def resolve(self, value, tokens):
        if value.startswith("#"):
            return value
        assert value in tokens, f"{value} is not declared in :root any more"
        return tokens[value]

    @pytest.mark.parametrize("label,fg,bg", PAIRS,
                             ids=[pair[0] for pair in PAIRS])
    def test_pair_meets_aa(self, label, fg, bg):
        tokens = self.tokens()
        ratio = contrast(self.resolve(fg, tokens), self.resolve(bg, tokens))
        assert ratio >= self.AA, (
            f"{label}: {fg} on {bg} scores {ratio:.2f}, AA needs {self.AA}")

    def test_a_chip_never_gets_a_background_of_its_own(self):
        """The pairs above assume a chip sits directly on the row.

        The first build gave chips a `background:var(--field)` pill and tinted
        variants, which made the measured pairs wrong the moment a row was
        hovered. Reintroducing any chip background silently invalidates every
        assertion above, so it fails here instead.
        """
        import re
        from jobfinder import web
        for rule in re.findall(r"\.chip[^{]*\{([^}]*)\}", web._PAGE):
            assert "background" not in rule, (
                f"a .chip rule sets a background: {rule!r}. The contrast pairs "
                f"in this class measure chip text against the ROW, so a chip "
                f"background has to be added to PAIRS as well.")


class TestEveryTabIsReachableOnAPhone:
    """The nav hides its scrollbar, so a tab past the right edge is invisible.

    `nav::-webkit-scrollbar{display:none}` is deliberate on a desktop, where the
    five tabs fit. On a 360px Android they do not: the descriptive labels measure
    516px and the nav gets 343px, which puts "Skills in demand" off-screen with
    no scrollbar to hint that it exists. The jargon labels this replaced were
    376px and did not fit either - measured 2026-09-30 - so the fix is a second,
    tighter label per tab rather than shorter wording everywhere.

    These assertions are structural, not pixel measurements: pytest has no
    layout engine, so what it can check is that the mechanism is still wired.
    """

    @staticmethod
    def page():
        from jobfinder import web
        return web._PAGE

    def test_every_tab_past_the_first_carries_both_labels(self):
        import re
        page = self.page()
        nav = page.split("<nav>", 1)[1].split("</nav>", 1)[0]
        buttons = re.findall(r"<button data-tab=\"(\w+)\"[^>]*>(.*?)</button>",
                             nav, re.DOTALL)
        assert len(buttons) == 5, f"expected 5 tabs, found {len(buttons)}"
        # "Today" is short enough in both layouts to need only one label.
        assert buttons[0][0] == "gate"
        for tab, inner in buttons[1:]:
            assert 'class="full"' in inner, f"{tab} has no wide label"
            assert 'class="tight"' in inner, (
                f"{tab} has no narrow label, so it can be pushed off a phone "
                f"screen with the scrollbar hidden")

    def test_the_breakpoint_swaps_which_label_shows(self):
        page = self.page()
        assert "nav .tight{display:none}" in page
        mobile = page.split("@media (max-width:620px){", 1)[1]
        assert "nav .full{display:none}" in mobile
        assert "nav .tight{display:inline}" in mobile

    def test_the_labels_do_not_carry_their_own_weight(self):
        """`.on` sets font-weight:500; a bare <b> would make every tab look on."""
        assert "nav button b{font-weight:inherit}" in self.page()

    def test_the_tight_labels_are_short_enough_to_fit(self):
        """A crude width budget, since there is no layout engine here.

        Measured in Chrome at 360px: the tight set renders 360px of nav content
        against 360px of client width, and the five labels total 26 characters.
        At 14px IBM Plex Sans a character averages under 8px and each button
        adds 24px of padding, so 26 chars is roughly 208 + 120 = 328px. 30
        characters is where it stops fitting, so that is the ceiling.
        """
        import re
        nav = self.page().split("<nav>", 1)[1].split("</nav>", 1)[0]
        tight = re.findall(r'class="tight">([^<]*)<', nav)
        assert len(tight) == 4
        total = len("Today") + sum(len(label) for label in tight)
        assert total <= 30, (
            f"the narrow tab labels total {total} characters ({tight}); past "
            f"30 the fifth tab goes off the edge of a 360px screen again")


class TestThePageDoesNotSpeakTheSystemsLanguage:
    """A vocabulary the code uses internally must not reach the reader.

    Every word below was on the page at some point and had to be translated:
    "requisition" is what an applicant tracking system calls a job, "eyeball"
    and "bucket" are the gate's names for its own verdicts, "guard" is what the
    six output checks are called in guards.py, and "gate" is the module. None of
    them mean anything to someone trying to find a job.

    Scoped to prose and control labels only. The words are legitimate inside
    code comments, CSS class names, element ids, the `/api/...` paths and
    `<code>` samples of CLI commands, all of which are stripped before matching.
    """

    BANNED = ("requisition", "eyeball", "bucket", "guard", "verdict",
              "needs_eyeball", "ungated", "page_count", "ats_text")

    @staticmethod
    def visible_prose():
        """The page's markup with code, comments, script and style removed."""
        import re
        from jobfinder import web
        html = web._PAGE
        # The <script> and <style> blocks hold comments and identifiers, and the
        # JS strings inside them are covered by the separate check below.
        html = re.sub(r"<style>.*?</style>", " ", html, flags=re.DOTALL)
        html = re.sub(r"<script>.*?</script>", " ", html, flags=re.DOTALL)
        html = re.sub(r"<!--.*?-->", " ", html, flags=re.DOTALL)
        html = re.sub(r"<code>.*?</code>", " ", html, flags=re.DOTALL)
        html = re.sub(r"<[^>]+>", " ", html)          # tags, so ids and classes go
        return html

    def test_no_banned_word_in_the_static_markup(self):
        prose = self.visible_prose().lower()
        for word in self.BANNED:
            assert word not in prose, (
                f'"{word}" is in the page\'s visible prose. It is the code\'s '
                f'word for the thing, not the reader\'s.')

    #: Characters that mean a string literal is code, markup or a fragment of a
    #: template literal rather than something a person reads. Includes ":" and
    #: "+", which cost nothing here - none of the page's 13 reader-facing
    #: literals contain either - and remove the last four false positives.
    CODEY = set("<>{}$;()=[]|&:+")

    @classmethod
    def prose_literals(cls):
        """String literals in the script that are sentences, not identifiers.

        Deliberately conservative: a literal is skipped unless it clearly reads
        as prose. That means a future banned word inside, say, a string with a
        colon in it would not be caught - a false negative, which is the right
        way for this to fail. It never blocks a correct change.
        """
        import re
        from jobfinder import web
        script = web._PAGE.split("<script>", 1)[1].rsplit("</script>", 1)[0]
        script = re.sub(r"//[^\n]*", " ", script)
        script = re.sub(r"/\*.*?\*/", " ", script, flags=re.DOTALL)
        # Single- and double-quoted literals of 4+ characters. Backtick template
        # literals are not matched: they interpolate, so a "literal" pulled out
        # of one is really a fragment of an expression.
        literals = re.findall(r"'([^'\\\n]{4,})'|\"([^\"\\\n]{4,})\"", script)
        flat = [part for pair in literals for part in pair if part]

        kept = []
        for text in flat:
            stripped = text.strip()
            if not stripped or " " not in stripped:
                continue
            if any(char in stripped for char in cls.CODEY):
                continue
            if stripped.startswith(("/", "#", ".", "data-")):
                continue
            # A class list: two or three lowercase-hyphen tokens, no English.
            tokens = stripped.split()
            if len(tokens) <= 3 and all(
                    re.fullmatch(r"[a-z][a-z-]*", tok) for tok in tokens):
                continue
            kept.append(text)
        return kept

    def test_the_prose_filter_actually_finds_the_pages_copy(self):
        """Guard on the guard: an over-strict filter would assert on nothing."""
        prose = self.prose_literals()
        assert len(prose) >= 8, f"only {len(prose)} literals kept: {prose}"
        assert any("match you" in text for text in prose)
        assert any("Need a" in text for text in prose)

    def test_no_banned_word_in_a_rendered_string(self):
        offenders = [(word, text) for text in self.prose_literals()
                     for word in self.BANNED if word in text.lower()]
        assert not offenders, (
            "the script writes the code's own vocabulary into the page: "
            + "; ".join(f'"{w}" in {t!r}' for w, t in offenders))
