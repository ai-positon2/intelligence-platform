"""Accounts the team does not manage (Riccobene and the others in tracker/paid_am.py NOT_MANAGED) are in no monitor's alert, whichever alert asks."""
import pytest

import app as app_module
from tracker import paid_am, paid_domains_scan


@pytest.mark.parametrize("name", ["Riccobene Associates Family Dentistry", "RICCOBENE", "Brush and Floss", "Commonwealth Dentistry", "Daniel I. Shapiro DDS", "Great Lakes Dental", "Dental Care Associates"])
def test_an_account_the_team_does_not_manage_is_not_managed(name):
    assert paid_am.is_managed(name) is False


@pytest.mark.parametrize("name", ["OIA", "Ft. Jesse", "Beta Bionics", "Monster Transmission", "Piedmont", "", None])
def test_an_account_the_team_manages_is_managed(name):
    assert paid_am.is_managed(name) is True


def test_the_inventory_every_monitor_reads_leaves_out_unmanaged_accounts_and_their_place_in_a_group(monkeypatch):
    accts = [{"id": "1", "name": "Riccobene - Harrisburg", "platform": "google", "group": "g"}, {"id": "2", "name": "OIA", "platform": "google", "group": "g"},
             {"id": "act_3", "name": "Brush and Floss", "platform": "meta", "group": ""}, {"id": "act_4", "name": "Beta Bionics", "platform": "meta", "group": ""}]
    monkeypatch.setattr(paid_domains_scan, "inventory", lambda store: (accts, [{"id": "g", "name": "MCC", "accountIds": ["1", "2"]}], ["p"]))
    kept, groups, problems = app_module._mon_inventory()
    assert [a["id"] for a in kept] == ["2", "act_4"] and groups == [{"id": "g", "name": "MCC", "accountIds": ["2"]}] and problems == ["p"]
