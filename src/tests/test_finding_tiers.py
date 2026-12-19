import pytest

from aletheore.finding_tiers import finding_tier


@pytest.mark.parametrize(
    ("finding", "expected"),
    [
        ({"confidence": "HIGH"}, "HIGH"),
        ({"confidence": "medium"}, "MEDIUM"),
        ({"confidence": "LOW"}, "INFO"),
        ({"confidence": "HIGH", "hint": True}, "INFO"),
        ({"evidence_type": "confirmed_flow"}, "HIGH"),
        ({"evidence_type": "confirmed_flow", "hint": True}, "INFO"),
        ({"evidence_type": "dangerous_api_variable_input"}, "MEDIUM"),
        ({"severity": "critical"}, "HIGH"),
        ({"severity": "major"}, "MEDIUM"),
        ({"severity": "minor"}, "INFO"),
    ],
)
def test_finding_tier_has_one_hint_first_mapping(finding, expected):
    assert finding_tier(finding) == expected
