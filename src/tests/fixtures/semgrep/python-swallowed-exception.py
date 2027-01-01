def swallowed_bare():
    try:  # ruleid: python-swallowed-exception
        operation()
    except:
        pass


def swallowed_named():
    try:  # ruleid: python-swallowed-exception
        operation()
    except Exception as exc:
        pass


def handled():
    try:  # ok: python-swallowed-exception
        operation()
    except Exception as exc:
        log_error(exc)
