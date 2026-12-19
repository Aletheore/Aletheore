"""Canonical confidence-tier mapping for findings and review surfaces."""


def finding_tier(finding: dict) -> str:
    """Return the effective review tier, honoring hint demotions first.

    Rule confidence is the preferred tier source. Tool severity is only a
    fallback for scanners that do not report confidence metadata.
    """
    if finding.get("hint") is True or str(finding.get("confidence", "")).upper() == "LOW":
        return "INFO"
    evidence_type = finding.get("evidence_type")
    if evidence_type == "confirmed_flow":
        return "HIGH"
    if evidence_type == "dangerous_api_variable_input":
        return "MEDIUM"
    confidence = str(finding.get("confidence", "")).upper()
    if confidence in {"HIGH", "MEDIUM"}:
        return confidence
    severity = str(finding.get("severity", "")).lower()
    if severity in {"blocker", "critical"}:
        return "HIGH"
    if severity == "major":
        return "MEDIUM"
    return "INFO"
