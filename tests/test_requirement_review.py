"""Job-specific evidence is advisory, current, owner-reviewed and safe to display."""

import json

import pytest

from jobfinder import catalog, config, private_pack, requirement_review, resume_workspace as studio, store


POSTING = "Required: Java and three years operating Kafka in production. Preferred: Python."
WORK = "- Built Java services and operated Kafka in production for three years."
TUTORIAL = "- Built Java services and completed a Kafka tutorial."


@pytest.fixture()
def posting(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "review.db")
    data = {"company": "Fictional Pearl", "title": "Backend Engineer",
            "official_url": "https://example.test/vacancies/AF12", "posting_id": "AF12",
            "source_seen_at": "2026-01-02", "requirements": POSTING, "location": "Bengaluru"}
    with store.session() as conn:
        private_pack.opening_rows(conn, [(2, data)])
        return list(catalog._rows(conn))[0]["catalog_id"]


def review(key, **changes):
    with store.session() as conn:
        row = {**catalog._lookup(conn, key), **changes}
        result = requirement_review.review(row, requirement_review.latest_version(conn, row))
        return json.loads(json.dumps(result))


def prepare(key, master, **changes):
    return studio._prepare(studio.Prepare(job=key, jd=POSTING, master=master, **changes))["id"]


def test_approved_requirement_evidence_changes_only_after_review(posting):
    first = review(posting)
    assert first["state"] == "missing" and first["version"] is None
    assert [row["kind"] for row in first["requirements"]] == ["required", "preferred"]
    with store.session() as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='resume_versions'").fetchone()
    v1 = prepare(posting, TUTORIAL)
    assert review(posting)["state"] == "unapproved"
    assert "tutorial" not in str(review(posting))
    studio._approve(v1, True)
    proof = review(posting)
    assert proof["state"] == "ready" and proof["version"] == v1
    required, optional = proof["requirements"]
    assert required["status"] == "partial" and required["evidence"] == TUTORIAL
    assert optional["status"] == "missing" and optional["evidence"] is None

    v2 = prepare(posting, f"Example\n{TUTORIAL}\n{WORK}", base_id=v1)
    assert review(posting)["state"] == "unapproved"
    assert "tutorial" not in str(review(posting))
    studio._approve(v2, True)
    proof = review(posting, last_seen="2026-12-13")
    required, optional = proof["requirements"]
    assert proof["version"] == v2
    assert required["status"] == "supported" and required["line"] == 3
    assert required["evidence"] == WORK and optional["status"] == "missing"
    assert required["text"] == "Java and three years operating Kafka in production."
    assert optional["text"] == "Python."
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM resume_versions").fetchone()[0] == 2


def test_no_proof_from_unrelated_stale_or_conflicting_versions(posting):
    studio._approve(prepare(posting, WORK), True)
    assert review(posting, catalog_id="job2", alias_ids=["job2"])["state"] == "missing"
    assert review(posting, catalog_id="job2", alias_ids=[posting, "job2"])["state"] == "ready"
    assert review(posting, identity_review=True)["state"] == "ambiguous"
    assert WORK not in str(review(posting, identity_review=True))
    with store.session() as conn:
        conn.execute("""UPDATE private_opening_evidence SET evidence =
                     json_set(evidence,'$.requirements','Minimum six years of Java.')""")
    changed = review(posting)
    assert changed["state"] == "stale" and WORK not in str(changed)
    assert changed["requirements"][0]["status"] == "unverified"
    assert changed["requirements"][0]["text"] == "Minimum six years of Java."


def test_exclude_unapproved_master_lines_and_contact_details(posting):
    private = "Java Kafka applicant@example.test\n- Operated Kafka in production. Phone: 1234567890"
    v1 = prepare(posting, private + "\n" + WORK, draft=private)
    studio._approve(v1, True)
    report = review(posting)
    assert WORK not in str(report) and "applicant" not in str(report)
    assert "1234567890" not in str(report)
    assert all(row["evidence"] is None for row in report["requirements"])


@pytest.mark.parametrize(("example", "expected"), [
    ("- Operated Kafka in production for 3 years.", "supported"),
    ("- Operated Kafka in production for two years.", "partial"),
    ("- Operated Kafka in production for less than 3 years.", "partial"),
    ("- Worked in Java for three years. Operated Kafka in production.", "partial"),
    ("- Built Kafka integrations for 3 years.", "partial"),
    ("- Studied Kafka for 3 years in a production tutorial.", "partial"),
    ("- No experience with Kafka in production.", "partial"),
    ("- Kafka, production, 3 years", "partial"),
    ("- Built a production service with JavaScript for 3 years.", "missing"),
    ("- Built services for 3 years.\n- Operated Kafka in production.", "partial"),
    (WORK, "supported"),
])
def test_duration_and_context_belong_to_the_work_example(example, expected):
    status, reason, *_ = requirement_review._match(
        "3+ years operating Kafka in production", list(requirement_review._lines(example))
    )
    assert status == expected, reason


def test_optional_heading_and_irrelevant_sections(posting):
    description = """Our company has 20 years of software experience.
    Requirements:
    - Java
    - A degree in computer science
    Preferred qualifications:
    • Python
    • At least 2 years with AWS.
    What we offer:
    - A generous bonus for Java developers.
    """
    rows = review(posting, requirements="", description=description)["requirements"]
    assert [(row["kind"], row["text"]) for row in rows] == [
        ("required", "Java"), ("required", "A degree in computer science"),
        ("preferred", "Python"), ("preferred", "At least 2 years with AWS.")
    ]


def test_unknown_skills_and_bounded_results(posting):
    empty = review(posting, requirements="", description="")
    assert empty["requirements"] == [] and "No clear requirements" in empty["note"]
    rows = review(posting, requirements="\n".join(f"Qualification {i}" for i in range(35)))
    assert rows["truncated"] and len(rows["requirements"]) == 24
    assert all(row["status"] == "unverified" for row in rows["requirements"])


def test_inline_headings_and_repeated_sections(posting):
    source = "Required: Java, Preferred: AWS.\nGood to have: Python."
    review_data = review(posting, requirements=source, description=source)
    assert [(r["text"], r["kind"]) for r in review_data["requirements"]] == [
        ("Java", "required"), ("AWS.", "preferred"), ("Python.", "preferred")
    ]


def test_skill_mention_does_not_decide_unrelated_conditions():
    lines = list(requirement_review._lines("- Built machine learning tools and deployed Python APIs."))
    assert requirement_review._match("Machine learning", lines)[0] == "supported"
    assert requirement_review._match("Python and Flink required", lines)[0] == "partial"
    assert requirement_review._match("Python or Go", lines)[0] == "partial"
    assert requirement_review._match("3 years of experience", lines)[0] == "unverified"
    assert requirement_review._match("Java", lines)[0] == "missing"


def test_monitor_edit_prevents_stale_evidence_before_catalog_refresh(posting):
    studio._approve(prepare(posting, WORK), True)
    with store.session() as conn:
        job = catalog._lookup(conn, posting)
        result = requirement_review.review(
            job, requirement_review.latest_version(conn, job), refresh_required=True)
    assert result["state"] == "stale" and WORK not in str(result)
    assert all(row["status"] == "unverified" for row in result["requirements"])


def test_distinguish_duration_in_multi_skill_sentence():
    text = "- Built Java services for three years and operated Kafka in production for a month."
    lines = list(requirement_review._lines(text))
    assert requirement_review._match("Java and three years operating Kafka in production.", lines)[0] == "partial"
