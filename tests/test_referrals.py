from jobfinder import referrals


CSV = """name,company,team,function,source,req_id
Contact A,Stripe,Payments,engineering,college_alumni,
Contact B,Stripe,Internal Systems,engineering,alumni_network,SWE-99
Contact C,Okta,Identity,engineering,college_alumni,
Contact D,Stripe,Marketing,marketing,college_alumni,
"""


class Job:
    company = "Stripe"
    title = "Software Engineer, Internal Systems"
    url = "https://x/SWE-99"
    req_id = "SWE-99"


def _dir(tmp_path):
    (tmp_path / "contacts.csv").write_text(CSV, encoding="utf-8")
    return tmp_path


def test_same_req_ranks_above_same_company(tmp_path):
    ranked = referrals.rank(referrals.load_contacts(_dir(tmp_path)), Job())
    assert ranked[0][0].name == "Contact B"          # matches req_id exactly


def test_other_companies_are_excluded(tmp_path):
    ranked = referrals.rank(referrals.load_contacts(_dir(tmp_path)), Job())
    assert "Contact C" not in [c.name for c, _, _ in ranked]


def test_same_company_wrong_function_ranks_last(tmp_path):
    ranked = referrals.rank(referrals.load_contacts(_dir(tmp_path)), Job())
    assert ranked[-1][0].name == "Contact D"


def test_every_result_carries_a_stated_reason(tmp_path):
    for _, score, reason in referrals.rank(
            referrals.load_contacts(_dir(tmp_path)), Job()):
        assert reason and isinstance(score, float)


def test_missing_directory_returns_empty(tmp_path):
    assert referrals.load_contacts(tmp_path / "absent") == []


def test_limit_is_honoured(tmp_path):
    assert len(referrals.rank(referrals.load_contacts(_dir(tmp_path)),
                              Job(), limit=1)) == 1


# --- Coverage the plan's six tests do not reach -----------------------------
# Tier 2 (team overlap, 70) is masked in every test above: Contact B is the only
# team match and his exact req_id puts him in tier 1 first. The other three
# cover the real JobPosting shape and the privacy boundary.


def test_team_overlap_outranks_same_company_engineering():
    """Tier 2 in isolation - no req id anywhere, so the ladder must fall to it."""
    contacts = [
        referrals.Contact("Contact A", "Stripe", "Payments", "engineering",
                          "college_alumni", ""),
        referrals.Contact("Contact E", "Stripe", "Internal Systems", "engineering",
                          "req_team_page", ""),
    ]

    class NoReqJob:
        company = "Stripe"
        title = "Software Engineer, Internal Systems"
        url = "https://x/apply"

    ranked = referrals.rank(contacts, NoReqJob())
    assert [c.name for c, _, _ in ranked] == ["Contact E", "Contact A"]
    assert ranked[0][1] == 70.0 and ranked[1][1] == 40.0


def test_legal_suffix_noise_does_not_break_the_company_match():
    """"Stripe" on the req must match "Stripe Inc" in a hand-typed CSV."""
    contacts = [referrals.Contact("Contact B", "Stripe Inc", "Internal Systems",
                                  "engineering", "alumni_network", "SWE-99")]
    assert referrals.rank(contacts, Job())[0][0].name == "Contact B"


def test_req_id_falls_back_to_the_apply_url():
    """JobPosting carries no req_id field, so tier 1 reads the URL tail.

    Without this the highest-value tier could never fire in production, since
    every real caller passes a discover.base.JobPosting.
    """
    from jobfinder.discover.base import JobPosting

    contacts = [
        referrals.Contact("Contact A", "Stripe", "Payments", "engineering",
                          "college_alumni", ""),
        referrals.Contact("Contact B", "Stripe", "Ops", "operations",
                          "alumni_network", "SWE-99"),
    ]
    job = JobPosting(source="workday:stripe", company="Stripe",
                     title="Software Engineer",
                     url="https://stripe.wd5.myworkdayjobs.com/job/SWE-99")

    ranked = referrals.rank(contacts, job)
    assert ranked[0][0].name == "Contact B" and ranked[0][1] == 100.0


def test_module_never_touches_the_database():
    """The local contact-ranking module must never persist contact rows."""
    import ast
    import inspect

    imported = set()
    for node in ast.walk(ast.parse(inspect.getsource(referrals))):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported.update(f"{node.module or ''}.{alias.name}"
                            for alias in node.names)

    assert not [name for name in imported
                if "store" in name or "sqlite" in name], imported
    assert not hasattr(referrals, "store")
    assert not any(name.startswith(("save", "persist", "write", "insert"))
                   for name in dir(referrals))


class TestJobAccessStyles:
    """A job reaches rank() as a dataclass OR as a sqlite3.Row.

    JobPosting uses attributes; store.get_job returns a sqlite3.Row, which
    supports subscripting and has no attribute access at all. rank() originally
    read the job with a bare getattr, so every Row silently yielded "" and the
    company filter matched nothing - `jf referrals <id>` reported "no contacts"
    against a CSV that plainly had them. These pin both styles.
    """

    CSV = ("name,company,team,function,source,req_id\n"
           "Contact A,Stripe,Internal Systems,engineering,college_alumni,\n"
           "Contact C,Okta,Identity,engineering,college_alumni,\n")

    def _contacts(self, tmp_path):
        (tmp_path / "c.csv").write_text(self.CSV, encoding="utf-8")
        return referrals.load_contacts(tmp_path)

    def test_ranks_a_sqlite3_row(self, tmp_path):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE jobs (company TEXT, title TEXT, url TEXT, "
                     "req_id TEXT)")
        conn.execute("INSERT INTO jobs VALUES (?,?,?,?)",
                     ("Stripe", "Software Engineer, Internal Systems",
                      "https://boards.greenhouse.io/stripe/jobs/SWE-99", ""))
        row = conn.execute("SELECT * FROM jobs").fetchone()
        ranked = referrals.rank(self._contacts(tmp_path), row)
        assert [c.name for c, _, _ in ranked] == ["Contact A"]

    def test_ranks_a_real_jobposting(self, tmp_path):
        from jobfinder.discover.base import JobPosting
        job = JobPosting(source="greenhouse:stripe", company="Stripe",
                         title="Software Engineer, Internal Systems",
                         url="https://x/jobs/SWE-99")
        ranked = referrals.rank(self._contacts(tmp_path), job)
        assert [c.name for c, _, _ in ranked] == ["Contact A"]

    def test_explicit_req_id_beats_the_url_fallback(self, tmp_path):
        from jobfinder.discover.base import JobPosting
        (tmp_path / "c.csv").write_text(
            "name,company,team,function,source,req_id\n"
            "Named,Stripe,Other Team,engineering,alumni_network,REF-42\n",
            encoding="utf-8")
        job = JobPosting(source="workday:stripe", company="Stripe",
                         title="Software Engineer", url="https://x/jobs/SWE-99",
                         req_id="REF42")
        contact, score, _ = referrals.rank(
            referrals.load_contacts(tmp_path), job)[0]
        assert contact.name == "Named"
        assert score == referrals.SAME_REQ
