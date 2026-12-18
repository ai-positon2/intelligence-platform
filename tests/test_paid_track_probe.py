"""The admin probe of what Meta's API says about a pixel's Diagnostics (tracker/paid_track_probe.py and /p2/paid-marketing/api/meta-pixel-diagnostics). No network."""
import os
import sys

import pytest

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as appmod  # noqa: E402
from tracker import paid_track_probe as pr  # noqa: E402


def test_it_asks_each_pixel_for_its_diagnostic_issues_with_the_account_and_reads_the_node_fields_of_the_first():
    asked = []

    def get(path, params):
        asked.append((path, dict(params)))
        if path.endswith("/adspixels"):
            return {"data": [{"id": "77", "name": "Site", "is_restricted_use": False, "data_use_setting": "EMPTY"}]}
        if path.endswith("/ads_signal_diagnostic_issues"):
            return {"data": [{"id": "900", "title": "Your event is blocked"}]}
        return {"id": "900", "metadata": {"fields": [{"name": "title"}]}}
    out = pr.probe("act_123456", get)
    assert ("/77/ads_signal_diagnostic_issues", {"ad_account_id": "123456", "limit": 25}) in asked and ("/900", {"metadata": 1}) in asked
    [px] = out["pixels"]
    assert px["id"] == "77" and px["fields"] == {"is_restricted_use": False, "data_use_setting": "EMPTY"} and px["issues"]["ok"] and px["issueNode"]["value"]["metadata"]["fields"][0]["name"] == "title"


def test_a_refusal_is_the_answer_not_an_error():
    def get(path, params):
        if path.endswith("/adspixels"):
            return {"data": [{"id": "77", "name": "Site"}]}
        raise RuntimeError("(#100) nonexisting field")
    out = pr.probe("act_123456", get)
    assert out["pixels"][0]["issues"]["ok"] is False and "nonexisting field" in out["pixels"][0]["issues"]["error"] and "issueNode" not in out["pixels"][0]

    def nope(path, params):
        raise RuntimeError("no token")
    assert pr.probe("act_1", nope)["pixelsRead"]["ok"] is False


@pytest.mark.parametrize("email,status", [("not-an-admin@position2.com", 403), ("divith.k@position2.com", 400)])
def test_the_route_is_for_admins_and_wants_an_account(email, status):
    c = appmod.app.test_client()
    with c.session_transaction() as sess:
        sess["google_user"] = {"email": email, "name": "T"}
    assert c.get("/p2/paid-marketing/api/meta-pixel-diagnostics").status_code == status
