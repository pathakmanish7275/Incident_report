from app.contracts import RiskFlag as R, Severity as S
from app.policy import combine, decide_status, most_urgent, rule_floor, text_risks


def test_ordering_p0_most_urgent():
    assert most_urgent(S.P3, S.P1, S.P2) == S.P1
    assert most_urgent(S.P0, S.P3) == S.P0


def test_model_saying_p3_cannot_lower_protected_floor():
    final, risks, reasons = combine(rule_level=S.P1, rule_risks={R.PRIVACY_EXPOSURE}, model_level=S.P3,
                                    model_risks=set(), prior_level=None, prior_risks=set())
    assert final == S.P1 and R.PRIVACY_EXPOSURE in risks and reasons


def test_model_can_raise():
    final, _, _ = combine(rule_level=S.P2, rule_risks=set(), model_level=S.P1, model_risks=set(),
                          prior_level=None, prior_risks=set())
    assert final == S.P1


def test_prior_urgency_and_risks_retained():
    final, risks, _ = combine(rule_level=S.P2, rule_risks=set(), model_level=S.P3, model_risks=set(),
                              prior_level=S.P0, prior_risks={R.WIDESPREAD_OUTAGE})
    assert final == S.P0 and R.WIDESPREAD_OUTAGE in risks


def test_cosmetic_vs_privacy_pair():
    a = "The heading on the invoice PDF is misaligned."
    b = a + " The name and address on it belong to someone I've never met."
    assert rule_floor(a, text_risks(a), False) == S.P3
    assert R.PRIVACY_EXPOSURE in text_risks(b) and rule_floor(b, text_risks(b), False) == S.P1


def test_uncertainty_separate_from_urgency():
    assert decide_status(S.P2, set(), needs_info=True).value == "NEEDS_INFORMATION"
    assert decide_status(S.P1, {R.PRIVACY_EXPOSURE}, needs_info=True).value == "URGENT_HUMAN_REVIEW"
