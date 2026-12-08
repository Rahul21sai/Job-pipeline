from datetime import date
import pytest
from jobfinder import outreach, store


def test_tracking_does_not_imply_delivery_or_create_application(tmp_path):
    with store.session(tmp_path / "s.db") as c:
        i = outreach.record(c, company="Example", role="SDE II", channel="HR email")
        assert c.execute("SELECT state FROM outreach_log").fetchone()[0] == "Drafted"
        with pytest.raises(ValueError):
            outreach.update(c, i, "Replied")
        assert outreach.update(c, i, "Sent by me", date(2026, 12, 15))
        assert not outreach.update(c, i, "Sent by me", date(2026, 12, 15))
        assert outreach.update(c, i, "Replied", date(2026, 12, 16))
        assert c.execute("SELECT due FROM outreach_log").fetchone()[0] is None
        assert c.execute("SELECT COUNT(*) FROM outreach_events").fetchone()[0] == 3
        assert c.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0


def test_no_silent_job_link_or_contact_record(tmp_path):
    with store.session(tmp_path / "s.db") as c:
        with pytest.raises(ValueError):
            outreach.record(c, job_id=37, channel="HR email")
        with pytest.raises(ValueError):
            outreach.record(c, company="name@example.com", role="SDE", channel="HR email")
