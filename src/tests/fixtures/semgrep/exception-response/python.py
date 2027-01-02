from flask import jsonify
from fastapi.responses import JSONResponse, PlainTextResponse
from flask import make_response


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


def unsafe_plain_text_handler():
    try:
        perform_operation()
    except Exception as error:
        return PlainTextResponse(str(error), status_code=500)  # ruleid: python-exception-text-in-http-response


def unsafe_json_response_handler():
    try:
        perform_operation()
    except Exception as error:
        return JSONResponse({"error": str(error)}, status_code=500)  # ruleid: python-exception-text-in-http-response


def unsafe_flask_response_handler():
    try:
        perform_operation()
    except Exception as error:
        return make_response(str(error), 500)  # ruleid: python-exception-text-in-http-response


def safe_plain_text_handler():
    try:
        perform_operation()
    except Exception as error:
        log_exception(error)
        return PlainTextResponse("Request failed", status_code=500)  # ok: python-exception-text-in-http-response
