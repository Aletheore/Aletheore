import inspect
import os
import sys

from flask import Blueprint, Flask, jsonify, request
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.flask import FlaskInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

app = Flask(__name__)
api = Blueprint("api", __name__, url_prefix="/api/v1")


@app.route("/")
def index():
    return jsonify(ok=True)


@app.route("/health")
def health():
    return jsonify(ok=True)


@app.route("/users/me")
def me():
    return jsonify(me=True)


@app.route("/users/<int:user_id>")
def get_user(user_id):
    return jsonify(id=user_id)


@app.route("/users/<user_id>/posts/<post_id>", methods=["GET", "DELETE"])
def user_post(user_id, post_id):
    return jsonify(user=user_id, post=post_id)


@app.route("/files/<path:name>")
def get_file(name):
    return jsonify(name=name)


@app.post("/orders")
def create_order():
    return jsonify(created=True), 201


@api.get("/items")
def list_items():
    return jsonify(items=[])


@api.get("/items/<int:item_id>")
def get_item(item_id):
    return jsonify(id=item_id)


app.register_blueprint(api)


@app.errorhandler(404)
def not_found(_):
    return jsonify(error="not found"), 404


@app.after_request
def stamp_truth(resp):
    """Ground truth comes from Flask's own dispatch, not from any Aletheore code."""
    if request.url_rule is not None:
        view = app.view_functions[request.endpoint]
        resp.headers["X-Truth-Route"] = request.url_rule.rule
        resp.headers["X-Truth-Handler"] = view.__name__
        resp.headers["X-Truth-File"] = os.path.relpath(inspect.getsourcefile(view), os.path.dirname(__file__))
    return resp


provider = TracerProvider(resource=Resource.create({"service.name": "otel-map-flask"}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=os.environ["OTEL_COLLECTOR"] + "/v1/traces")))
trace.set_tracer_provider(provider)
FlaskInstrumentor().instrument_app(app)

if __name__ == "__main__":
    try:
        app.run(port=int(sys.argv[1]))
    finally:
        provider.shutdown()
