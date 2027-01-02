import secrets

state = secrets.token_urlsafe(32)  # ok: oauth-state-not-random


def begin_oauth():
    return {"state": state}
# ok: oauth-state-not-random
class Serializable:
    def __getstate__(self):
        state = super().__getstate__()
        state.pop("request", None)
        return state
