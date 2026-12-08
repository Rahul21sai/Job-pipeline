from types import SimpleNamespace
from datetime import datetime, timezone, timedelta
import pytest
from jobfinder import config, store, workbench


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    called = []

    def mail(path, *, send, zone, coverage):
        assert "Source checks" in coverage
        called.append(("mail", send))
        return "preview / accepted"

    def funding(conn):
        called.append(("funding", 0))
        return {k: {"status": "ok"} for k in workbench.leads.FEEDS}

    return called, mail, funding


@pytest.mark.parametrize(
    "notes,rows,mailstate,code",
    [
        (["greenhouse:sample: 1 posting(s)"], 1, "send checked", 0),
        (["greenhouse:sample failed: Timeout"], 0, "held", 1),
        (["A: 2 posting(s)", "B failed: Timeout"], 2, "send checked", 1),
        (["A: 0 posting(s)"], 0, "send checked", 0),
    ],
)
def test_sweeps(base, notes, rows, mailstate, code):
    called, mail, funding = base

    def sweep(*a, **kw):
        return SimpleNamespace(postings=[1] * rows, new_count=rows, notes=notes)

    assert workbench.run(send=True, sweep=sweep, mail=mail, funding=funding) == code
    assert (("mail", True) in called) == (mailstate == "send checked")
    with store.session() as conn:
        row = conn.execute("SELECT * FROM workbench_runs").fetchone()
        assert row["mail"] == mailstate and row["finished"]


def test_weekly_refresh_and_costs_off_by_default(base):
    called, mail, funding = base

    def sweep(*a, **kw):
        assert kw["classify"] is False
        return SimpleNamespace(postings=[1], new_count=1, notes=["A: 1 posting(s)"])

    now = datetime(2026, 12, 9, 3, tzinfo=timezone.utc)
    for delta in [0, 1, 8]:
        assert not workbench.run(
            sweep=sweep, mail=mail, funding=funding, now=now + timedelta(days=delta)
        )
    assert called.count(("funding", 0)) == 2
    assert called.count(("mail", False)) == 3


def test_digest_contains_coverage_and_private_next_steps(tmp_path):
    from jobfinder import leads, mail_digest, outreach
    from datetime import date

    path = tmp_path / "with_inbox.db"
    with store.session(path) as c:
        leads.add_signal(
            c,
            kind="funding",
            title="Example raises seed round",
            url="https://example.org/fund",
            published="2026-12-08",
        )
        i = outreach.record(c, company="Example", role="Backend Engineer", channel="Founder or CTO")
        outreach.update(c, i, "Sent by me", date(2026, 12, 8))
    body = mail_digest.run(
        path, now=datetime(2026, 12, 9, 6, tzinfo=timezone.utc), coverage="Partial coverage."
    )
    assert "Partial coverage." in body and "funding" in body.lower()
    assert "https://example.org/fund" in body and "due 2026-12-08" in body
