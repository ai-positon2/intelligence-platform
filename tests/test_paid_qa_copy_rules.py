"""QA Agent: check 1.4 (ad copies) hands the Ad Copy Checker's rule findings to the reviewer as evidence (tracker/paid_qa_auto.py). No network."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tracker import paid_qa_auto as qa  # noqa: E402


class Ctx:
    channel = "SEARCH"

    def __init__(self, heads, descs=("We offer implants today.",)):
        self._rows = [{"adGroup": {"id": "10"}, "adGroupAd": {"status": "ENABLED", "ad": {"id": "1", "type": "RESPONSIVE_SEARCH_AD", "finalUrls": ["https://acme.example"],
                      "responsiveSearchAd": {"headlines": [{"text": h} for h in heads], "descriptions": [{"text": d} for d in descs]}}}}]

    def rows(self, name):
        return self._rows if name == "ads" else []

    def unread(self, *names):
        return None


def test_check_1_4_names_the_copy_errors_the_rules_find_and_does_not_decide_them():
    found = qa.r_adcopies(Ctx(["Made In The Usa", "Book Today!!", "Quality Dental Care"]))
    assert found["result"] is None                                                                      # the reviewer confirms or dismisses: a rule never crosses this box
    assert "Usa" in found["found"] and "!!" in found["found"] and "possible error" in found["found"]


def test_check_1_4_with_nothing_found_says_what_the_rules_covered_and_leaves_grammar_to_the_reviewer():
    found = qa.r_adcopies(Ctx(["Made In The USA", "Quality Dental Care"]))
    assert found["result"] is None and "No spelling" in found["found"] and "grammar" in found["found"]
