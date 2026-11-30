"""Fixes from the 2026-11-30 review of the sent emails, one test per problem.

* The W912CH-27-D-A002 gist said "with no competition reason stated in the notice" though SAM.gov's form gives
  far1 (FAR 6.302-1, only one responsible source): the models now see SAM's justification authority, and a gist
  that says no reason is stated is rejected when the authority is known.
* "Posted 2026-11-28" is shown as "Posted Nov 28".
* SAM's product/service code prefix ("6515--", "Q201--") is not shown in titles.
* A quote that stops mid-sentence ("...reviews of competitive proposals,") runs on to the end of its sentence, or
  ends in an ellipsis.
"""
from federal_ja.analysis.text import Document, Page
from federal_ja.digest import model, render, site, verify
from federal_ja.digest.candidates import (
    NOTICE_COLS,
    build_candidates,
    sam_authority_label,
)

from .test_digest import candidate, notice, pick

SAI_GIST = "Firm-fixed-price award for an M240 chute assembly to SAI Industries, with no competition reason stated in the notice."


def _sai(code="far1", ext=None):
    meta = notice("sai", "2026-11-29T11:00:00+00:00", "2026-11-28 10:00:00",
                  title="Justification for CHUTE ASSY, FLEX FEED, M240, NSN: 1005-01-172-3038")
    meta["sam_justification_authority"] = code
    text = ("Justification for Sole Source Contract W912CH-27-D-A002. A firm-fixed-price contract for the M240 "
            "chute assembly will be awarded to SAI Industries.")
    doc = Document("sai", dict(meta), [Page("r1", "JA.pdf", 1, "native", text)])
    return build_candidates([meta], {"sai": doc}, {}, {"sai": ext} if ext else {})[0]


def test_the_authority_column_is_read_and_labelled_as_sam_describes_it():
    assert "sam_justification_authority" in NOTICE_COLS
    assert sam_authority_label({"sam_justification_authority": "far1"}) == \
        "FAR 6.302-1 - Only one responsible source (except brand name)"
    assert sam_authority_label({"sam_justification_authority": "FAR13"}) == "FAR 13.5 - Simplified Procedures for One Source"
    assert sam_authority_label({"sam_justification_authority": "zz9"}) == "zz9"   # unknown code: shown bare
    assert sam_authority_label({"sam_justification_authority": None}) is None


def test_both_models_see_the_authority_on_the_card():
    card = model.card(_sai(), model.SCREEN_CHARS)
    assert "SAM.gov justification authority (the agency's selection on the notice form): FAR 6.302-1" in card
    assert "justification authority" not in model.card(_sai(code=None), model.SCREEN_CHARS)
    assert '"SAM.gov justification authority" line' in model.CONFIG["screen"]["prompt"]


def test_no_reason_gist_is_rejected_when_the_authority_is_known():
    p = verify.check_gist(SAI_GIST, _sai())
    assert any(x.startswith("says no reason is stated") for x in p), p
    # the extraction's quote-checked authority counts too
    p = verify.check_gist(SAI_GIST, _sai(code=None, ext={"authority_cited": "FAR 6.302-1"}))
    assert any(x.startswith("says no reason is stated") for x in p), p
    # with no authority anywhere the sentence may be true, so this check leaves it alone
    assert verify.check_gist(SAI_GIST, _sai(code=None)) == []
    # saying what the authority is passes: the label counts as the notice's metadata
    assert verify.check_gist("Sole-source M240 chute assembly from SAI Industries under FAR 6.302-1, only one "
                             "responsible source.", _sai()) == []


def test_no_reason_phrasings_seen_in_sent_gists():
    # every such gist in the 35 sent digests through 2026-11-30 (5 of the 9 notices had a SAM authority code)
    said = ["Firm-fixed-price award for an M240 chute assembly to SAI Industries, with no competition reason stated in the notice.",
            "Controls modernization for DC VA pneumatic tube system, labeled sole source to TransLogic with no stated justification in notice.",
            "Soft-skills training courses for Army cemeteries staff delivered by MS Teams; no sole-source reason given.",
            "Software app development and sustainment for MARFORRES Azure system; the notice gives no competition rationale beyond the sole-source award.",
            "Replacement of a chiller at a federal correctional facility; the document gives no competition reason.",
            "Limited-source justification for an aviation part NSN, with no further justification text provided.",
            "Award without stating a reason.", "The reason for sole sourcing is not given."]
    for g in said:
        assert verify.NO_REASON.search(g), g
    fine = ["185 hydraulic servovalves from Parker-Hannifin, justified by proprietary technical data and no responses to sources sought.",
            "Enterprise Financial Times online subscription for ITC analysts, justified as no comparable alternative source.",
            "Secret Service intends to sole-source parking lot rental from Bath & Tennis Club, stating no alternate sources exist.",
            "Sole source because no other vendor can provide the part per the justification cited.",
            "Bridge while no competition is possible."]
    for g in fine:
        assert not verify.NO_REASON.search(g), g


def test_posted_date_is_shown_as_month_and_day():
    c = candidate()
    picks, _ = verify.verify_picks({"picks": [pick()]}, {"n1": c})
    b = render.body(picks, {"n1": c}, 1, {"from_label": "a", "to_label": "b"})
    assert "*Posted Oct 20, award 36C10X26C0001" in b and "2026-10-20" not in b
    view = render.pick_view(picks[0], c)
    assert "Posted Oct 20," in site._pick_html(view)
    assert render.posted_label("2026-11-02 10:00:00") == "Nov 2"


def test_product_service_code_prefix_is_not_shown_in_titles():
    assert render.clean_title("6515--GE AIRSTRIP CERNER EHRM UPGRADE (VA-26-00092488) Notice of Intent-Sole Source") \
        == "GE AIRSTRIP CERNER EHRM UPGRADE (VA-26-00092488) Notice of Intent-Sole Source"
    assert render.clean_title("Q201--Sherman CBOC JOFOC - PCS 12-01-2026 to 11-30-2027").startswith("Sherman CBOC")
    assert render.clean_title("AN41-- ****Intent to Sole Source*****").startswith("****Intent")
    assert render.clean_title("F-15 Control Generator") == "F-15 Control Generator"
    c = candidate()
    c.meta["title"] = "6515--GE AIRSTRIP CERNER EHRM UPGRADE"
    row = render.notice_rows([c], [])[0]
    assert row["title"] == "GE AIRSTRIP CERNER EHRM UPGRADE"
    assert "6515--" not in render.all_notices([c], [])


def test_a_quote_cut_mid_sentence_runs_on_or_ends_in_an_ellipsis():
    page = ("Competitively soliciting for these work items is not feasible as it would delay returning to a mission "
            "posture since award will require a procurement action lead time of 381 days plus the time to "
            "accomplish repairs. Next sentence.")
    assert verify.finish_quote("award will require a procurement action lead time of 381 days", page) == \
        "award will require a procurement action lead time of 381 days plus the time to accomplish repairs."
    dla = ("To protect the best interest of the Government and mitigate substantial protest risks, the evaluation "
           "team conducted highly rigorous reviews of competitive proposals, [REDACTED]\n\n[REDACTED] more text.")
    q = "the evaluation team conducted highly rigorous reviews of competitive proposals,"
    assert verify.finish_quote(q, dla) == "the evaluation team conducted highly rigorous reviews of competitive proposals…"
    # a finished sentence is left alone
    done = "Market research found no other source."
    assert verify.finish_quote(done, done) == done
    # and in the checks: the stored quote is the run-on one, and it is still the document's text
    c = candidate()
    picks, _ = verify.verify_picks({"picks": [pick(quotes=[{"text": "The Government lost all of its contracting "
                                                                    "staff to the", "page": ""}], value="",
                                                   why="The agency lost all of its contracting staff.")]}, {"n1": c})
    t = picks[0]["quotes"][0]["text"]
    assert t.endswith("before the current contract expires."), t


def test_the_nov30_sent_gist_would_now_be_dropped():
    kept, dropped = verify.verify_gists({"sai": SAI_GIST}, {"sai": _sai()})
    assert kept == {} and dropped[0]["reason"].startswith("says no reason is stated")


def test_a_code_added_quote_does_not_end_with_the_next_paragraph_number():
    doc = Document("x", {}, [Page("r1", "JA.pdf", 1, "native",
                                  "2. The contract was awarded for $31,378,288.00 on the basis of adequate competition. "
                                  "3. Description of the supplies.")])
    q = verify.find_amount_passage(doc, [(31_378_288.0, 1.0)])
    assert q == "The contract was awarded for $31,378,288.00 on the basis of adequate competition.", q
    assert verify._TRAILING_ENUM.sub("", "It is worth $5 million. b.") == "It is worth $5 million."
    assert verify._TRAILING_ENUM.sub("", "It is worth $5 million per FAR 6.302-1.") == \
        "It is worth $5 million per FAR 6.302-1."
