"""How sure we are that an item's chosen release is the right one.

Worked out when the release is chosen, from the identification result already
saved on the item (no API call), and stored with the item so it survives
re-identification. The collector can override the level afterwards; the basis
keeps saying how the match was made.
"""

from __future__ import annotations

LEVELS = ("high", "medium", "low")

# Matcher verdict -> certainty when the collector picks that verdict's candidate
# themselves (no comparison decided it).
_PICKED_FROM_VERDICT = {
    "confident": "medium",  # picked a candidate other than the clear winner
    "pressing": "medium",  # right album; pressing unconfirmed
    "ambiguous": "low",
    "weak": "low",
}


def match_certainty(identify: dict | None, release_id: int) -> tuple[str | None, str]:
    """(level, basis) for choosing `release_id`, given the item's last
    identification result. Level is None when nothing measured it (a manual
    Discogs search); basis is a short sentence for the record page."""
    identify = identify or {}
    candidates = {c["id"]: c for c in identify.get("candidates", [])}
    assessment = identify.get("assessment") or {}
    compare = identify.get("compare") or {}

    if compare.get("choice") == release_id:
        level = compare.get("confidence") if compare.get("confidence") in LEVELS else "medium"
        answers = len(compare.get("answers") or [])
        how = (
            f"after you answered {answers} question{'s' * (answers != 1)}"
            if answers
            else "by comparing your photos with the close candidates"
        )
        reason = (compare.get("reasoning") or "").strip()
        return level, f"Chosen {how}." + (f" {reason}" if reason else "")

    if release_id in candidates:
        verdict = assessment.get("verdict")
        score = candidates[release_id].get("score")
        scored = f" (score {score:g})" if isinstance(score, (int, float)) else ""
        if verdict == "confident" and assessment.get("release_id") == release_id:
            return "high", f"Matched automatically from your photos{scored}."
        level = _PICKED_FROM_VERDICT.get(verdict or "", "low")
        return level, f"You picked it from the photo matches{scored}."

    return None, "You chose it from a Discogs search."
