from functools import wraps

from flask import Flask, abort, jsonify, request
from flask_login import current_user, login_required
from flask_jwt_extended import jwt_required

app = Flask(__name__)


def admin_only(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            abort(403)
        return view(*args, **kwargs)
    return wrapped


@app.route("/health")
def health():
    return jsonify(ok=True), 200


@app.route("/me")
@login_required
def me():
    return jsonify({})


@app.get("/token-protected")
@jwt_required()
def token_protected():
    return jsonify({})


@app.post("/items")
@login_required
def create_item():
    return jsonify(request.get_json()), 201


@app.delete("/items/<int:item_id>")
@admin_only
def delete_item(item_id):
    return "", 204


@app.get("/items/<int:item_id>")
def get_item(item_id):
    return jsonify({}), 404
