"""Run beside test_roletrail_pilot.py in an isolated copy of the source."""
import pytest
from tests import test_roletrail_pilot as prior
from tests.test_roletrail_pilot import isolate, scenario  # noqa: F401

def test_narrowing_holds_then_removes_from_queue(scenario):  # noqa: F811
    db, sent = scenario
    prior.pref()
    prior.poll(60, prior.post())
    prior.pref(titles=["AI Engineer"])
    assert prior.send(db,62) is None
    print('After saved change', prior.stage(db), 'pending', prior.monitor.status_report()['sources'][0]['pending'])
    prior.poll(120, prior.post())
    print('After new poll', prior.stage(db), 'pending', prior.monitor.status_report()['sources'][0]['pending'])
    assert prior.stage(db) == 'non_target'
    assert not sent and prior.send(db,122) is None

@pytest.mark.parametrize('age', [0, 660, 7200])
def test_waiting_for_new_observation_after_clock_rollback(scenario, age):  # noqa: F811
    db, sent = scenario
    prior.pref()
    item=prior.post()
    item.pop('first_published')
    prior.poll(60,item)
    now=prior.NOW+65-age
    prior.ms.repair_clock(db,now)
    current=prior.outage.feeds_current(db,now)
    status=prior.ms.dispatch(db,now,{},clock=lambda:now)
    print('Clock back by',age, 'feeds current',current,'delivery',status)
    assert len(sent)==int(age==0)
