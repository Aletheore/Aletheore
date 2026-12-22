from flask import jsonify


def unsafe_handler():
    try:
        perform_operation()
    except Exception as error:
        return jsonify(error=str(error))  # ruleid: python-exception-text-in-http-response


def safe_handler():
    try:
        perform_operation()
    except Exception as error:
        log_exception(error)
        return jsonify(error="Request failed")  # ok: python-exception-text-in-http-response
