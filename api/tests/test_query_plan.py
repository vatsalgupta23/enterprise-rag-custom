import pytest

from app.providers.base import ProviderUnavailable, Usage
from app.providers.fakes import FakeEmbedder
from app.providers.gateway import AiGateway
from app.search.query_plan import Turn, plan_query


class Rewriter:
    model_id = "rewriter"
    safe_for_private_data = True

    def __init__(self, reply="", error=None):
        self.reply, self.error, self.calls = reply, error, 0

    def generate_json(self, system, user, schema):
        self.calls += 1
        if self.error:
            raise self.error
        return schema(question=self.reply), Usage("rewriter", 0, 0)


def plan(question, history=(), model=None):
    return plan_query(
        question, history, AiGateway("fictional", model or Rewriter(), FakeEmbedder(), None)
    )


@pytest.mark.parametrize(
    ("question", "codes"),
    [
        ("114", {"114"}),
        ("B-114", {"114"}),
        ("Batch No. 114", {"114"}),
        ("batch no.114?", {"114"}),
        ("batch 114 ka test certificate", {"114"}),
        ("बैच ११४ का सर्टिफिकेट", {"114"}),
        ("बैच 114का सर्टिफिकेट", {"114"}),
        ("purity of (114), and 127", {"114", "127"}),
        ("open ZDC/COA/0114", {"ZDCCOA0114"}),
        ("invoice 0311", {"0311", "311"}),
        ("INV-0311", {"INV0311", "311"}),
        ("batch \u2018114\u2019", {"114"}),
        ("batch 2026", {"2026"}),
        ("invoices from March 2026", set()),
        ("invoice dated 14/03/2026", set()),
        ("orders on 14 March 2026", set()),
        ("what is the flash point", set()),
    ],
)
def test_codes(question, codes):
    assert set(plan(question).codes) == codes


@pytest.mark.parametrize(
    ("question", "doc_type"),
    [
        ("COA for 114", "test_certificate"),
        ("batch 114 ka test certificate", "test_certificate"),
        ("टेस्ट सर्टिफिकेट दिखाओ", "test_certificate"),
        ("MSDS of the solvent", "safety_data_sheet"),
        ("TDS for Thinner", "technical_data_sheet"),
        ("Brightcoat ka PO", "purchase_order"),
        ("June ka bill", "invoice"),
        ("बिल दिखाओ", "invoice"),
        ("when does the water license expire", "licence"),
        ("agreement with the carrier", "contract"),
        ("sampling SOP", "procedure"),
        ("does the invoice match the purchase order", None),
        ("boiler certificate", None),
        ("who can be reached in an emergency", None),
        ("can I depot the drums", None),
    ],
)
def test_document_type(question, doc_type):
    assert plan(question).doc_type == doc_type


@pytest.mark.parametrize(
    ("question", "month", "year"),
    [
        ("certificates from March 2026", 3, 2026),
        ("invoice of 14/03/2026", 3, 2026),
        ("Sept orders", 9, None),
        ("मार्च 2026 का बिल", 3, 2026),
        ("invoices in may", 5, None),
        ("5 May invoice", 5, None),
        ("who may enter the store", None, None),
        ("licences of 2023", None, 2023),
        ("batch 2026", None, None),
        ("purity of 114", None, None),
    ],
)
def test_dates(question, month, year):
    found = plan(question)
    assert (found.month, found.year) == (month, year)


def test_first_question_makes_no_language_call():
    model = Rewriter()
    assert plan("What is the purity of batch 114?", model=model).text.startswith("What is")
    assert model.calls == 0


HISTORY = [Turn("What is the purity of batch 114?", "99.2 % [1]")]


def test_follow_up_is_rewritten_once():
    model = Rewriter("What is the moisture of batch 114?")
    found = plan("and moisture?", HISTORY, model)
    assert model.calls == 1
    assert found.text == "What is the moisture of batch 114?"
    assert found.codes == ("114",)


def test_code_dropped_by_the_rewrite_is_kept():
    found = plan("and for 127?", HISTORY, Rewriter("What is the purity of the other batch?"))
    assert "127" in found.codes


@pytest.mark.parametrize("model", [Rewriter(""), Rewriter(error=ProviderUnavailable("down"))])
def test_follow_up_still_works_without_the_language_model(model):
    found = plan("and moisture?", HISTORY, model)
    assert "moisture" in found.text and found.codes == ("114",)
