def build_url(base, dynamic_path):
    return compose(base, dynamic_path) if dynamic_path is not None else base  # ruleid: python-partial-fallback-return


def require_path(base, dynamic_path):
    if dynamic_path is None:
        raise ValueError("path is required")
    return compose(base, dynamic_path)
