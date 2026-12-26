class ProjectState:
    pass


def build_migration_state():
    state = ProjectState()  # ok: oauth-state-not-random
    return {"project_state": state}
