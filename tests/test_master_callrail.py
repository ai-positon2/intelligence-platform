"""The Master Agent's callrail tool (tracker/master_tools.py, paid_calls.get_all). No network: the CallRail calls are replaced."""
import json

from tracker import master_chat as mc
from tracker import master_tools as T
from tracker import paid_calls as pc

ACC = "ACC" + "a1" * 16
CAL = "CAL" + "b2" * 16


class Ads:
    def __init__(self, out=None, fail=None):
        self.out, self.fail, self.calls = out if out is not None else {"calls": [{"id": CAL, "source": "Google Ads", "customer_name": "Jane Roe", "customer_phone_number": "+15551234567",
                                                                                  "transcription": "hello", "recording": "https://x", "duration": 61, "tags": [{"name": "lead"}]}],
                                                                       "total_records": 1}, fail, []

    def callrail(self, path, params, paged):
        self.calls.append((path, params, paged))
        if self.fail:
            raise self.fail
        return self.out


def tools(ads):
    return T.Tools(route=lambda p, q: (200, {}), accounts=lambda: [], ads=ads)


def test_only_the_call_tracking_paths_are_read_and_callers_are_never_returned():
    ads = Ads()
    t = tools(ads)
    out = json.loads(t.callrail({"path": "a/%s/calls" % ACC, "params": {"start_date": "2026-12-01", "per_page": 100}}))
    assert ads.calls[0] == ("a/%s/calls.json" % ACC, {"start_date": "2026-12-01", "per_page": "100"}, True)
    row = out["rows"][0]
    assert out["rowCount"] == 1 and row["duration"] == 61 and row["tags"] == [{"name": "lead"}]
    assert not {"customer_name", "customer_phone_number", "transcription", "recording"} & set(row)
    ads.out = {"total_results": {"total_calls": 5}, "grouped_results": [{"key": "Google Ads", "total_calls": 5}]}
    out = json.loads(t.callrail({"path": "a/%s/calls/summary" % ACC, "params": {"group_by": "source"}}))
    assert out["rowCount"] == 1 and ads.calls[-1][2] is False
    for bad in ({"path": "a/%s/form_submissions" % ACC}, {"path": "a/%s/text-messages" % ACC}, {"path": "a/%s/calls/%s/recording" % (ACC, CAL)},
                {"path": "../x"}, {"path": "a/ACC123/calls"}, {"path": "a/%s/calls" % ACC, "params": {"api_key": "x"}}, {}):
        assert "error" in json.loads(t.callrail(bad)), bad


def test_callrails_own_error_comes_back_and_a_server_without_it_says_so():
    e = pc.AdsError("The CallRail key cannot read this account.", status=403, detail="no")
    out = json.loads(tools(Ads(fail=e)).callrail({"path": "a"}))
    assert "cannot read" in out["error"]
    assert "not available" in json.loads(tools(None).callrail({"path": "a"}))["error"]


def test_a_list_is_followed_through_its_pages():
    seen = []

    def http(url, headers, params, timeout):
        seen.append(params["page"])
        class R:
            status_code, headers_ = 200, {}
            headers = {}
            def json(self):
                return {"calls": [{"id": str(params["page"])}], "page": params["page"], "per_page": 250, "total_pages": 3, "total_records": 3}
        return R()
    import os
    os.environ[pc.ENV] = "k"
    out = pc.get_all("a/%s/calls.json" % ACC, {"start_date": "2026-12-01"}, http=http)
    assert seen == [1, 2, 3] and [c["id"] for c in out["calls"]] == ["1", "2", "3"] and out["total_records"] == 3


def test_the_model_is_given_the_tool_a_step_label_and_the_prompt_section():
    assert "callrail" in T.CODE_TOOL_NAMES and "callrail" in T.TOOL_NAMES
    assert T.step_label("callrail", {"path": "a/%s/calls/summary" % ACC}) == "Querying CallRail (a/account/calls/summary)"
    text = json.dumps(mc.__dict__.get("SYSTEM_PROMPT", "")) + " ".join(str(v) for v in vars(mc).values() if isinstance(v, str))
    assert "CALLRAIL QUERIES" in text and "HIPAA" in text
