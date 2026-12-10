"""Discovery parsers, tested against recorded response shapes.

No network. Each fixture mirrors the documented shape of the real endpoint, so
these tests catch parser regressions without depending on a live board.
"""
import json

import pytest

from jobfinder.discover import ats_boards, rss
from jobfinder.discover.base import JobPosting, dedupe, html_to_text
from jobfinder.discover.manual import read_jd

GREENHOUSE_FIXTURE = {
    "jobs": [
        {
            "id": 1,
            "title": "Software Engineer, Backend",
            "updated_at": "2026-08-01T10:00:00-04:00",
            "location": {"name": "Bengaluru, India"},
            "absolute_url": "https://boards.greenhouse.io/acme/jobs/1",
            "content": "&lt;p&gt;We use &lt;strong&gt;Java&lt;/strong&gt; and AWS.&lt;/p&gt;",
        },
        {
            "id": 2,
            "title": "Staff Engineer",
            "location": {"name": "Remote"},
            "absolute_url": "https://boards.greenhouse.io/acme/jobs/2",
            "content": "&lt;p&gt;10+ years required.&lt;/p&gt;",
        },
    ]
}

LEVER_FIXTURE = [
    {
        "text": "Backend Engineer",
        "categories": {"location": "Bangalore", "team": "Platform"},
        "hostedUrl": "https://jobs.lever.co/acme/abc",
        "descriptionPlain": "Python, PostgreSQL, REST APIs.",
    }
]

ASHBY_FIXTURE = {
    "jobs": [
        {
            "title": "AI Engineer",
            "location": "Remote - India",
            "jobUrl": "https://jobs.ashbyhq.com/acme/xyz",
            "descriptionPlain": "LangChain, RAG, vector databases.",
            "publishedAt": "2026-08-10T00:00:00Z",
        }
    ]
}


@pytest.fixture
def stub_fetch(monkeypatch):
    """Replace the HTTP layer with a payload lookup."""
    payloads: dict[str, str] = {}

    def fake_fetch(url, timeout=None):
        for fragment, body in payloads.items():
            if fragment in url:
                return body
        raise AssertionError(f"unexpected fetch: {url}")

    monkeypatch.setattr(ats_boards, "fetch", fake_fetch)
    monkeypatch.setattr(rss, "fetch", fake_fetch)
    return payloads


class TestGreenhouse:
    def test_parses_postings(self, stub_fetch):
        stub_fetch["boards-api.greenhouse.io"] = json.dumps(GREENHOUSE_FIXTURE)
        jobs = ats_boards.greenhouse("acme", company="Acme")
        assert len(jobs) == 2
        first = jobs[0]
        assert first.title == "Software Engineer, Backend"
        assert first.company == "Acme"
        assert first.location == "Bengaluru, India"
        assert first.url.endswith("/jobs/1")
        assert first.posted_at == "2026-08-01"
        assert first.source == "greenhouse:acme"

    def test_unescapes_double_encoded_html(self, stub_fetch):
        """Greenhouse returns HTML-escaped HTML; naive parsing leaves &lt;p&gt;."""
        stub_fetch["boards-api.greenhouse.io"] = json.dumps(GREENHOUSE_FIXTURE)
        description = ats_boards.greenhouse("acme")[0].description
        assert "Java" in description and "AWS" in description
        assert "&lt;" not in description and "<p>" not in description

    def test_company_display_name_comes_from_the_map(self, stub_fetch):
        """Board tokens are lowercase slugs; "openai" would land in the PDF
        title and filename."""
        stub_fetch["boards-api.greenhouse.io"] = json.dumps(GREENHOUSE_FIXTURE)
        assert ats_boards.greenhouse("gitlab")[0].company == "GitLab"

    def test_unknown_token_falls_back_to_itself(self, stub_fetch):
        stub_fetch["boards-api.greenhouse.io"] = json.dumps(GREENHOUSE_FIXTURE)
        assert ats_boards.greenhouse("somestartup")[0].company == "somestartup"

    def test_content_is_not_requested_by_default(self, stub_fetch, monkeypatch):
        """?content=true across ~20 boards means 7,000 descriptions, a
        three-minute fetch and a 48MB database."""
        seen = {}

        def record(url, timeout=None):
            seen["url"] = url
            return json.dumps(GREENHOUSE_FIXTURE)

        monkeypatch.setattr(ats_boards, "fetch", record)
        ats_boards.greenhouse("acme")
        assert "content=true" not in seen["url"]
        ats_boards.greenhouse("acme", with_content=True)
        assert "content=true" in seen["url"]

    def test_non_json_raises_board_error(self, stub_fetch):
        stub_fetch["boards-api.greenhouse.io"] = "<html>404</html>"
        with pytest.raises(ats_boards.BoardError):
            ats_boards.greenhouse("nope")

    def test_probe_reports_failure_without_raising(self, stub_fetch):
        stub_fetch["boards-api.greenhouse.io"] = "<html>404</html>"
        ok, message = ats_boards.probe("greenhouse", "nope")
        assert not ok
        assert "BoardError" in message

    def test_probe_reports_success(self, stub_fetch):
        stub_fetch["boards-api.greenhouse.io"] = json.dumps(GREENHOUSE_FIXTURE)
        ok, message = ats_boards.probe("greenhouse", "acme")
        assert ok
        assert "2 posting" in message

    def test_probe_rejects_unknown_board_type(self):
        ok, message = ats_boards.probe("workday", "jpmc")
        assert not ok
        assert "unknown board type" in message


class TestLeverAndAshby:
    def test_lever(self, stub_fetch):
        stub_fetch["api.lever.co"] = json.dumps(LEVER_FIXTURE)
        jobs = ats_boards.lever("acme")
        assert jobs[0].title == "Backend Engineer"
        assert jobs[0].location == "Bangalore"
        assert "PostgreSQL" in jobs[0].description

    def test_ashby(self, stub_fetch):
        stub_fetch["api.ashbyhq.com"] = json.dumps(ASHBY_FIXTURE)
        jobs = ats_boards.ashby("acme")
        assert jobs[0].title == "AI Engineer"
        assert jobs[0].posted_at == "2026-08-10"
        assert "LangChain" in jobs[0].description

    def test_all_three_adapters_are_registered(self):
        assert set(ats_boards.BOARD_KINDS) == {"greenhouse", "lever", "ashby"}
        for kind in ats_boards.BOARD_KINDS:
            assert callable(ats_boards.adapter(kind))

    def test_adapter_resolves_at_call_time(self, monkeypatch):
        """A dict of function objects captured at import would freeze the
        reference and silently ignore this override."""
        monkeypatch.setattr(ats_boards, "greenhouse",
                            lambda token, company=None: ["sentinel"])
        assert ats_boards.adapter("greenhouse")("acme") == ["sentinel"]

    def test_unknown_kind_resolves_to_none(self):
        assert ats_boards.adapter("workday") is None


class TestRss:
    FEED = """<?xml version="1.0"?>
    <rss version="2.0"><channel>
      <item>
        <title>Backend Engineer at Acme Corp (Remote)</title>
        <link>https://example.com/jobs/1</link>
        <description>&lt;p&gt;Java and Spring&lt;/p&gt;</description>
        <pubDate>2026-08-01</pubDate>
      </item>
      <item>
        <title>Data Scientist</title>
        <link>https://example.com/jobs/2</link>
        <description>Python, pandas</description>
      </item>
    </channel></rss>"""

    ATOM = """<?xml version="1.0"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <title>AI Engineer at Beta</title>
        <link href="https://example.com/a"/>
        <summary>LLMs and RAG</summary>
        <published>2026-08-05T00:00:00Z</published>
      </entry>
    </feed>"""

    def test_rss_items(self):
        jobs = rss.parse(self.FEED, "rss:test")
        assert len(jobs) == 2
        assert jobs[0].title == "Backend Engineer"
        assert jobs[0].company == "Acme Corp"
        assert jobs[0].url == "https://example.com/jobs/1"
        assert "Java" in jobs[0].description

    def test_title_without_company_uses_the_fallback(self):
        jobs = rss.parse(self.FEED, "rss:test", company_fallback="Fallback Inc")
        assert jobs[1].company == "Fallback Inc"

    def test_atom_namespaced_entries(self):
        jobs = rss.parse(self.ATOM, "rss:test")
        assert len(jobs) == 1
        assert jobs[0].title == "AI Engineer"
        assert jobs[0].company == "Beta"
        assert jobs[0].url == "https://example.com/a"

    def test_malformed_xml_returns_empty(self):
        assert rss.parse("<not xml", "rss:test") == []


@pytest.mark.parametrize("board", [ats_boards.greenhouse, ats_boards.lever, ats_boards.ashby])
def test_board_error_payload_is_not_an_empty_board(board, monkeypatch):
    monkeypatch.setattr(ats_boards, "_json", lambda _: {"error": "temporarily unavailable"})
    with pytest.raises(ats_boards.BoardError):
        board("acme")


@pytest.mark.parametrize("response", ["<not xml", "<html>Temporarily unavailable</html>"])
def test_fetch_feed_reports_invalid_response(response, monkeypatch):
    monkeypatch.setattr(rss, "fetch", lambda _: response)
    with pytest.raises(ValueError, match="Feed did not return"):
        rss.fetch_feed("https://example.com/feed")


class TestHtmlToText:
    def test_drops_script_style_and_nav(self):
        html = ("<html><head><style>p{color:red}</style>"
                "<script>var x=1;</script></head><body>"
                "<nav>Home About</nav><h1>Backend Engineer</h1>"
                "<p>You will write <b>Java</b>.</p>"
                "<footer>Privacy Policy</footer></body></html>")
        text = html_to_text(html)
        assert "Backend Engineer" in text
        assert "Java" in text
        assert "color:red" not in text
        assert "var x" not in text
        assert "Home About" not in text
        assert "Privacy Policy" not in text

    def test_decodes_entities(self):
        assert "R&D" in html_to_text("<p>R&amp;D team</p>")

    def test_respects_the_length_cap(self):
        assert len(html_to_text("<p>" + "x " * 20000 + "</p>", limit=500)) <= 500

    def test_block_tags_become_line_breaks(self):
        text = html_to_text("<li>One</li><li>Two</li>")
        assert "One" in text and "Two" in text
        assert "OneTwo" not in text


class TestFingerprintAndDedupe:
    def make(self, **kw):
        base = dict(source="s", company="Amazon", title="SDE",
                    location="Bengaluru")
        base.update(kw)
        return JobPosting(**base)

    def test_identical_postings_share_a_fingerprint(self):
        assert self.make().fingerprint == self.make().fingerprint

    def test_url_is_excluded_from_identity(self):
        assert (self.make(url="https://a").fingerprint
                == self.make(url="https://b").fingerprint)

    def test_case_and_punctuation_are_normalised(self):
        assert (self.make(company="AMAZON!", title="S.D.E.").fingerprint
                == self.make(company="amazon", title="sde").fingerprint)

    def test_initialised_company_names_match(self):
        """J.P. Morgan and JP Morgan are one employer, not two."""
        assert (self.make(company="J.P. Morgan Chase & Co.").fingerprint
                == self.make(company="JP Morgan Chase").fingerprint)

    def test_corporate_suffixes_are_ignored(self):
        assert (self.make(company="Amazon India Pvt Ltd").fingerprint
                == self.make(company="Amazon").fingerprint)

    def test_different_location_is_a_different_job(self):
        assert (self.make(location="Bengaluru").fingerprint
                != self.make(location="Hyderabad").fingerprint)

    def test_real_target_companies_do_not_collide(self):
        """Over-aggressive normalisation would merge unrelated employers."""
        names = ["Goldman Sachs", "Visa", "Apple", "Salesforce", "Shell", "AMD",
                 "American Express", "myKaarma", "Target", "Coca Cola",
                 "Infosys", "Stripe", "Databricks"]
        prints = {self.make(company=n).fingerprint for n in names}
        assert len(prints) == len(names)

    def test_dedupe_keeps_the_richest_description(self):
        postings = [self.make(description="short"),
                    self.make(description="a far longer description here"),
                    self.make(description="mid length")]
        result = dedupe(postings)
        assert len(result) == 1
        assert result[0].description == "a far longer description here"

    def test_dedupe_backfills_a_missing_url(self):
        postings = [self.make(url="https://real", description="short"),
                    self.make(url="", description="much longer description")]
        result = dedupe(postings)
        assert result[0].url == "https://real"
        assert result[0].description == "much longer description"

    def test_dedupe_preserves_distinct_jobs(self):
        assert len(dedupe([self.make(title="SDE"),
                           self.make(title="Backend Engineer")])) == 2


class TestReadJd:
    def test_inline_text_wins(self):
        assert read_jd(jd_text="  hello  ") == "hello"

    def test_from_file(self, tmp_path):
        path = tmp_path / "jd.txt"
        path.write_text("Java and AWS", encoding="utf-8")
        assert read_jd(jd_file=str(path)) == "Java and AWS"

    def test_missing_file_names_the_path(self, tmp_path):
        with pytest.raises(FileNotFoundError) as excinfo:
            read_jd(jd_file=str(tmp_path / "nope.txt"))
        assert "nope.txt" in str(excinfo.value)

    def test_no_source_is_an_error(self):
        with pytest.raises(ValueError):
            read_jd()

    def test_file_with_odd_encoding_does_not_crash(self, tmp_path):
        path = tmp_path / "jd.txt"
        path.write_bytes(b"Caf\xe9 and na\xefve bytes")
        assert "and" in read_jd(jd_file=str(path))


class TestWorkdayIsSearchedByPlace:
    """An unsearched Workday call returns a tenant's global board in its own
    order, capped near 220 rows. For Visa that meant 73 rows, almost none in
    India, and the best-matched requisition in research was never fetched."""

    def test_terms_come_from_the_profile_minus_india_and_remote(self):
        from jobfinder.discover import workday_search_terms

        class Profile:
            locations = ["Bangalore", "Bengaluru", "Hyderabad", "India",
                         "Remote", "bengaluru"]

        # "India" substring-matches "Indiana"; "Remote" matches nothing useful.
        assert workday_search_terms(Profile()) == ["Bangalore", "Bengaluru",
                                                   "Hyderabad"]

    def test_an_empty_profile_still_searches_somewhere(self):
        from jobfinder.discover import workday_search_terms

        class Profile:
            locations = []

        assert workday_search_terms(Profile()) == ["Bengaluru"]

    @pytest.mark.usefixtures("unconfigured_discovery")
    def test_every_seed_is_searched_once_per_place(self, monkeypatch):
        from jobfinder import config
        from jobfinder.discover import run_sources, workday

        calls = []
        monkeypatch.setattr(workday, "jobs",
                            lambda t, s, si, c, search="", **kw:
                            calls.append((t, search)) or [])
        monkeypatch.setattr(workday, "SEEDS",
                            [("visa", "wd5", "Visa", "Visa")])

        class Profile:
            locations = ["Bengaluru", "Hyderabad", "India"]
            target_titles = ["Software Engineer"]
            skills = []

        run_sources(Profile(), config, verbose=False)
        assert sorted(calls) == [("visa", "Bengaluru"), ("visa", "Hyderabad")]
