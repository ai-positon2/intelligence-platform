"""Auction Insights: reading Google's export and the filters (tracker/paid_auction.py)."""
import pytest

from tracker import paid_auction as a

CSV = (b"Auction insights report\n\"Nov 9, 2026 - Dec 6, 2026\"\n"
       b"Display URL domain,Impr. share,Overlap rate,Position above rate,Top of page rate,Abs. Top of page rate,Outranking share\n"
       b"You,45.20%,--,--,70.10%,30.00%,--\n"
       b"rival.com,30.00%,60.00%,70.00%,80.00%,40.00%,35.00%\n"
       b"small.com,< 10%,12.00%,20.00%,50.00%,10.00%,80.00%\n"
       b"mid.com,22.00%,25.00%,55.00%,60.00%,20.00%,45.00%\n")


def parsed():
    return a.parse_export(CSV, "x.csv")


def names(out):
    return [r["domain"] for r in out["rows"]]


def test_reads_the_export_and_marks_small_values_approximate():
    p = parsed()
    assert [r["domain"] for r in p["rows"]] == ["You", "rival.com", "small.com", "mid.com"]
    small = p["rows"][2]
    assert small["imprShare"] == 0.05 and small["approx"] is True
    assert p["rows"][0]["isYou"] and p["rows"][0]["overlap"] is None
    assert p["rows"][1]["positionAbove"] == 0.7 and "Nov 9" in p["title"]


def test_reads_utf16_tab_separated_with_segments():
    text = ("Auction insights report\nCampaign\tDisplay URL domain\tImpr. share\tOverlap rate\tPosition above rate\tTop of page rate\tAbs. Top of page rate\tOutranking share\n"
            "Brand\tYou\t80%\t--\t--\t90%\t60%\t--\nBrand\trival.com\t20%\t40%\t10%\t50%\t20%\t70%\nGeneric\trival.com\t30%\t60%\t80%\t70%\t30%\t20%\n")
    p = a.parse_export(text.encode("utf-16"), "y.tsv")
    assert p["dims"] == ["campaign"] and p["options"]["campaign"] == ["Brand", "Generic"]
    out = a.analyse(p["rows"], {"campaign": "generic"})
    assert names(out) == ["rival.com"] and out["rows"][0]["overlap"] == 0.6
    both = a.analyse(p["rows"], {"groupBy": "campaign"})
    assert {(r["group"], r["domain"]) for r in both["rows"]} == {("Brand", "rival.com"), ("Generic", "rival.com")}


@pytest.mark.parametrize("bad", [b"", b"just,some,text\n1,2,3\n", b"Display URL domain,Foo,Bar\nx,1,2\n"])
def test_a_file_that_is_not_the_report_is_refused(bad):
    with pytest.raises(a.BadFile):
        a.parse_export(bad)


def test_filters_on_the_metrics():
    rows = parsed()["rows"]
    assert names(a.analyse(rows, {})) == ["rival.com", "mid.com", "small.com"]
    assert names(a.analyse(rows, {"minOverlap": 20})) == ["rival.com", "mid.com"]
    assert names(a.analyse(rows, {"minPositionAbove": 50, "sort": "domain", "direction": "asc"})) == ["mid.com", "rival.com"]
    assert names(a.analyse(rows, {"maxOutranking": 40})) == ["rival.com"]
    assert names(a.analyse(rows, {"outrankingUs": "true"})) == ["rival.com", "mid.com"]
    assert names(a.analyse(rows, {"domains": "riv, mid", "exclude": "mid"})) == ["rival.com"]
    assert names(a.analyse(rows, {"limit": 10, "sort": "imprShare", "direction": "asc"})) == ["small.com", "mid.com", "rival.com"]
    assert names(a.analyse(rows, {"minOverlap": "abc"})) == ["rival.com", "mid.com", "small.com"]


def test_limit_caps_the_rows_but_not_the_count():
    out = a.analyse(parsed()["rows"], {"limit": 10})
    assert out["matching"] == 3
    out = a.analyse(parsed()["rows"], {"limit": 25})
    assert len(out["rows"]) == 3


def test_flags_findings_and_our_own_row():
    out = a.analyse(parsed()["rows"], {"you": True})
    assert out["you"]["imprShare"] == 0.452
    by = {r["domain"]: r for r in out["rows"]}
    assert by["rival.com"]["flags"] == ["outranks us"] and by["small.com"]["flags"] == ["we beat them"]
    texts = " ".join(f["text"] for f in out["findings"])
    assert "outrank us" in texts and "rival.com" in texts and "45%" in texts


def test_compare_with_an_earlier_file():
    earlier = a.parse_export(CSV.replace(b"rival.com,30.00%,60.00%", b"rival.com,30.00%,40.00%").replace(b"mid.com", b"old.com"), "e.csv")["rows"]
    out = a.analyse(parsed()["rows"], {"sort": "change"}, earlier)
    by = {r["domain"]: r for r in out["rows"]}
    assert by["rival.com"]["change"] == 0.2 and by["mid.com"]["isNew"] is True and by["small.com"]["isNew"] is False
    assert names(a.analyse(parsed()["rows"], {"newOnly": "1"}, earlier)) == ["mid.com"]
    assert any("not in the earlier file" in f["text"] for f in out["findings"])


def test_the_filter_list_is_complete_and_unique():
    keys = [f["key"] for f in a.FILTERS]
    assert len(keys) == len(set(keys)) >= 20
    for k in ("domains", "exclude", "campaign", "device", "minOverlap", "minPositionAbove", "outrankingUs", "groupBy", "sort", "limit"):
        assert k in keys
