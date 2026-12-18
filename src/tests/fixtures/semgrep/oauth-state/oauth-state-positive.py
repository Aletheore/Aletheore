state = "fixed-state-value"  # ruleid: oauth-state-not-random


def begin_oauth():
    return {"state": state}
