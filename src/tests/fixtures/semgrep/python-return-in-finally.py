def hides_error():
    try:  # ruleid: python-return-in-finally
        raise ValueError("failure")
    finally:
        return None


def preserves_error():
    try:
        operation()
    finally:
        cleanup()
    return None  # ok: python-return-in-finally


def returning_from_try_is_not_suppression():
    try:
        return 1  # ok: python-return-in-finally
    finally:
        cleanup()
