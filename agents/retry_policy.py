"""One checkpointed correction budget shared by classification and verification."""

MAX_REVISIONS = 1
ENABLE_MINOR_RECLASSIFICATION = False


def revision_count(state):
    count = state.get("revision_count")
    if count is None:
        # Old checkpoints did not count specialist transfers. Do not grant them
        # a fresh budget after any recorded failed verification or transfer.
        count = int(bool(state.get("tries", 0)))
        count = max(count, int(any(
            entry.get("route_mismatch") for entry in state.get("classification_trace", [])
        )))
    if type(count) is not int or count < 0:
        return MAX_REVISIONS  # Corrupt state fails closed.
    return count


def can_revise(state):
    return (state.get("revision_target") in {"major", "minor"}
            and (state.get("revision_target") != "minor" or ENABLE_MINOR_RECLASSIFICATION)
            and revision_count(state) < MAX_REVISIONS)


def reserve_revision(state):
    """Persist the budget BEFORE another model call, including on resume."""
    count = revision_count(state)
    if not can_revise(state):
        return {"revision_count": count, "revision_pending": False,
                "classification_status": "review_required"}
    return {"revision_count": count + 1, "revision_pending": True,
            "classification_status": "revising"}


def after_revision(state):
    return "registration" if state.get("revision_pending") else "privacy"


def after_registration(state):
    return "revision" if state.get("classification_mismatch") and can_revise(state) else "verification"


def after_verification(state):
    return "revision" if state.get("problems") and can_revise(state) else "privacy"
