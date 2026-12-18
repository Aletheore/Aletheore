import secrets

state = secrets.token_urlsafe(32)  # ok: oauth-state-not-random


def begin_oauth():
    return {"state": state}
