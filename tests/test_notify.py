import sqlite3

from jobfinder import eligibility, notify, report


class Cfg:
    TELEGRAM_BOT_TOKEN = "t"
    TELEGRAM_CHAT_ID = "c"


def _row(company, title, location, url="https://x", reasons="eligible"):
    return {"company": company, "title": title, "location": location,
            "url": url, "eligibility_reasons": reasons, "fit_score": 72.0}


def test_digest_puts_eligible_first_and_eyeball_second():
    text = notify.format_digest(
        [_row("Visa", "Software Engineer", "IN - Bengaluru")],
        [_row("Stripe", "Software Engineer", "Bangalore")],
        when="2026-09-28")
    assert text.index("Visa") < text.index("Stripe")
    assert "1" in text


def test_digest_with_nothing_eligible_says_so_plainly():
    text = notify.format_digest([], [], when="2026-09-28")
    assert "no" in text.lower()
    # An eligible req is a rare event - Visa had 1 of 45. An empty day is the
    # normal case and must not read as a failure.


def test_digest_uses_current_role_preferences_for_saved_verdicts():
    text = notify.format_digest(
        [_row("First", "Civil Engineer I", "Bengaluru"),
         _row("Second", "Software Engineer in Test", "Bengaluru")],
        [_row("Third", "LLM Research Engineer", "Bengaluru")],
        when="2026-09-28",
    )
    assert "0 match you, 1 need your look" in text
    assert "LLM Research Engineer" in text
    assert "Civil Engineer" not in text and "Software Engineer in Test" not in text


def test_digest_never_dumps_the_whole_board():
    many = [_row(f"C{i}", "Software Engineer", "Bengaluru") for i in range(200)]
    text = notify.format_digest(many, [], when="2026-09-28")
    assert len(text) < 4096          # Telegram's hard message limit
    assert "200" in text             # but the true count is still stated


def test_unconfigured_send_is_false_not_an_exception():
    class Empty:
        TELEGRAM_BOT_TOKEN = ""
        TELEGRAM_CHAT_ID = ""
    assert notify.configured(Empty()) is False
    assert notify.send("hi", Empty()) is False


def test_send_failure_returns_false_and_never_raises(monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("network down")
    monkeypatch.setattr(notify, "_post", boom)
    assert notify.send("hi", Cfg()) is False


# ── rows arrive as sqlite3.Row, not objects ──────────────────────────────────
def test_digest_reads_sqlite_rows_by_key():
    # store.list_by_eligibility returns sqlite3.Row. Attribute access on one
    # raises AttributeError, so the formatter must index with [].
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT 'Visa' AS company, 'Software Engineer' AS title, "
        "'IN - Bengaluru' AS location, 'https://x' AS url, "
        "'degree-substitutable' AS eligibility_reasons, "
        "72.0 AS fit_score").fetchone()
    text = notify.format_digest([row], [], when="2026-09-28")
    assert "Visa" in text
    # The reason field was read - but it prints translated now, not raw.
    # "degree-substitutable" is the gate's own vocabulary; what reaches the
    # phone is what it means for the reader.
    assert "Confirm whether your degree meets the alternative" in text


def test_digest_tolerates_a_row_missing_optional_keys():
    text = notify.format_digest([{"company": "Visa", "title": "SDE"}], [],
                                when="2026-09-28")
    assert "Visa" in text


def test_truncated_digest_says_how_many_it_left_out():
    many = [_row(f"C{i}", "Software Engineer", "Bengaluru") for i in range(200)]
    text = notify.format_digest(many, [], when="2026-09-28")
    assert "more" in text.lower()
    assert len(text) <= 4096


def test_eyeball_section_is_also_capped():
    many = [_row(f"C{i}", "Software Engineer", "Bengaluru") for i in range(300)]
    text = notify.format_digest(many[:150], many[150:], when="2026-09-28")
    assert len(text) <= 4096
    assert "150" in text            # both true totals stated
    # Asserting the reader-facing phrase, not the bucket name: the section used
    # to be headed "NEEDS AN EYEBALL", which is the gate's word for it and not
    # anyone else's.
    assert "need your look" in text.lower()


def test_send_returns_true_when_telegram_accepts(monkeypatch):
    seen = {}

    def fake_post(url, payload):
        seen["url"], seen["payload"] = url, payload
        return True

    monkeypatch.setattr(notify, "_post", fake_post)
    assert notify.send("hi", Cfg()) is True
    assert seen["url"].endswith("/bott/sendMessage")
    assert seen["payload"]["chat_id"] == "c"
    assert seen["payload"]["text"] == "hi"


def test_configured_is_false_when_a_config_has_no_telegram_keys():
    # config.py does not carry the Telegram keys yet - that is Task 10's step.
    # An absent attribute must read as unconfigured, not blow up.
    class Bare:
        pass
    assert notify.configured(Bare()) is False
    assert notify.send("hi", Bare()) is False


# ── report tables (plain dicts, so this is a unit test) ──────────────────────
def test_channel_table_makes_the_referral_gap_visible():
    rows = [{"channel": "referral", "sent": 3, "responded": 2, "interviews": 1},
            {"channel": "cold_apply", "sent": 40, "responded": 1,
             "interviews": 0}]
    text = report.channel_table(rows)
    assert "referral" in text and "cold_apply" in text
    assert "40" in text
    # Raw counts alone hide the 6.4%-vs-0.18% gap; the rate has to be shown.
    assert "66.7%" in text


def test_channel_table_never_divides_by_zero():
    text = report.channel_table([{"channel": "unknown", "sent": 0,
                                  "responded": 0, "interviews": 0}])
    assert "unknown" in text


def test_channel_table_with_no_rows_is_not_an_error():
    assert report.channel_table([]).strip()


def test_latency_table_labels_the_buckets_in_words():
    text = report.latency_table([{"bucket": "knockout", "n": 4},
                                 {"bucket": "human", "n": 1},
                                 {"bucket": "silence", "n": 22}])
    assert "an ATS form answer" in text
    assert "someone read it" in text
    assert "queue filtering" in text
    assert text.index("knockout") < text.index("human") < text.index("silence")


def test_latency_table_shows_a_bucket_the_store_did_not_return():
    # A missing bucket means zero, not missing data.
    text = report.latency_table([{"bucket": "silence", "n": 3}])
    assert "knockout" in text
    assert "human" in text


class TestInferredEvidenceIsMarked:
    """A verdict resting on the model's read is not as strong as one resting on
    a stated requirement. Both are legitimately eligible - Step 2 exists to
    answer postings that state no number - but on the first live run 8 of 29
    rested on inference and every one was a posting listing "experience with X"
    as a skill while stating no years at all. One was a presales role."""

    STATED = {"company": "Databricks", "title": "AI Engineer",
              "location": "Remote - India", "url": "https://x/1",
              "fit_score": 94,
              "eligibility_reasons": ["requires 0y, has 0.9y from employment "
                                      "start", "location matches"]}
    INFERRED = {"company": "VDocs Health", "title": "Founding AI Engineer",
                "location": "Noida", "url": "https://x/2", "fit_score": 85,
                "eligibility_reasons": ["classifier band ZERO_TO_TWO against "
                                        "0.9y from employment start"]}

    def test_only_the_inferred_row_is_marked(self):
        text = notify.format_digest([self.STATED, self.INFERRED], [],
                                    when="2026-09-29")
        assert f"Founding AI Engineer {notify.INFERRED_MARK}" in text
        before = text.split("Founding AI Engineer")[0]
        assert notify.INFERRED_PHRASE not in before

    def test_a_stated_row_carries_no_marker(self):
        text = notify.format_digest([self.STATED], [], when="2026-09-29")
        assert notify.INFERRED_PHRASE not in text

    def test_it_survives_a_sqlite_row(self):
        """Rows arrive as sqlite3.Row with reasons stored as a JSON string."""
        import json
        import sqlite3
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE j (company TEXT, title TEXT, location TEXT, "
                     "url TEXT, fit_score REAL, eligibility_reasons TEXT)")
        conn.execute("INSERT INTO j VALUES (?,?,?,?,?,?)",
                     ("VDocs", "Founding AI Engineer", "Noida", "", 85.0,
                      json.dumps(["classifier band ZERO_TO_TWO against 0.9y"])))
        row = conn.execute("SELECT * FROM j").fetchone()
        assert notify.INFERRED_MARK in notify.format_digest(
            [row], [], when="2026-09-29")

    def test_the_caveat_is_stated_once_not_twice(self):
        """The title line carries the mark and the reason line drops it.

        `eligibility.explain` puts the same phrase on the years chip, so without
        the strip in `_reasons` a three-line block said "AI's read, not stated"
        twice - which reads as two independent caveats rather than one fact.
        """
        text = notify.format_digest([self.INFERRED], [], when="2026-09-29")
        assert text.count(notify.INFERRED_PHRASE) == 1

    def test_the_inference_phrase_matches_what_eligibility_emits(self):
        """notify strips a literal suffix that eligibility.py owns the wording of.

        If that wording changes, the strip silently stops matching and the
        digest prints the caveat twice again. This is the assertion that fails
        instead.
        """
        checks = eligibility.explain(self.INFERRED["eligibility_reasons"])
        years = [c for c in checks if c["topic"] == "years"]
        assert years, "the classifier-band reason should produce a years check"
        assert years[0]["text"].endswith(notify._INFERENCE_SUFFIX)


class TestLongLocationsDoNotEatTheDigest:
    """Some boards return every city a posting covers. One live row listed 15
    Delhi-area names at 188 characters - 4.6% of the whole 4096-character
    message spent on one field, in a digest where only 14 of 29 rows fit."""

    LONG = ("Noida, Delhi, West Delhi, South Delhi, Central Delhi, New Delhi, "
            "North Delhi, East Delhi, South West Delhi, North East Delhi, "
            "North West Delhi, Ghaziabad, Greater Noida, Gurgaon, Hyderabad")

    def _row(self, location):
        return {"company": "VDocs Health", "title": "Founding AI Engineer",
                "location": location, "url": "https://x/1", "fit_score": 84,
                "eligibility_reasons": ["requires 0y, has 0.9y"]}

    def test_a_long_location_is_trimmed(self):
        text = notify.format_digest([self._row(self.LONG)], [],
                                    when="2026-09-29")
        line = next(line for line in text.splitlines() if "Noida" in line)
        assert len(line.strip()) < 60
        assert "+more" in line

    def test_it_trims_at_a_comma_so_it_reads_as_a_place(self):
        text = notify.format_digest([self._row(self.LONG)], [],
                                    when="2026-09-29")
        line = next(line for line in text.splitlines() if "Noida" in line)
        # Not mid-word: "South Del +more" would be worse than one city fewer.
        assert "Del +more" not in line

    def test_a_short_location_is_untouched(self):
        text = notify.format_digest([self._row("Bengaluru, India")], [],
                                    when="2026-09-29")
        assert "Bengaluru, India | fit 84" in text
        assert "+more" not in text

    def test_a_missing_location_is_not_invented(self):
        text = notify.format_digest([self._row("")], [], when="2026-09-29")
        assert "+more" not in text
        assert "fit 84" in text
