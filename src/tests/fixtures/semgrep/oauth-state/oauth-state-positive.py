def begin_oauth():
    state = "fixed-state-value"  # ruleid: oauth-state-not-random
    return {"state": state}
