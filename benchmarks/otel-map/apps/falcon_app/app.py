import os
import sys
from wsgiref.simple_server import WSGIRequestHandler, make_server

import falcon
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.falcon import FalconInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(resource=Resource.create({"service.name": "otel-map-falcon"}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=os.environ["OTEL_COLLECTOR"] + "/v1/traces")))
trace.set_tracer_provider(provider)
FalconInstrumentor().instrument()


class Truth:
    """Ground truth from Falcon's own router: `req.uri_template` is the template it matched."""

    def process_response(self, req, resp, resource, req_succeeded):
        if resource is not None and req.uri_template and not resp.status.startswith("405"):
            resp.set_header("X-Truth-Route", req.uri_template)
            resp.set_header("X-Truth-Handler", type(resource).__name__)  # the scanner names a Falcon route by its resource class
            resp.set_header("X-Truth-File", "app.py")


def reply(resp, **body):
    resp.media = body


class Index:
    def on_get(self, req, resp):
        reply(resp, ok=True)


class Health:
    def on_get(self, req, resp):
        reply(resp, ok=True)


class Me:
    def on_get(self, req, resp):
        reply(resp, me=True)


class User:
    def on_get(self, req, resp, user_id):
        reply(resp, id=user_id)


class Post:
    def on_get(self, req, resp, user_id, pid):
        reply(resp, uid=user_id, pid=pid)

    def on_delete(self, req, resp, user_id, pid):
        reply(resp, uid=user_id, pid=pid)


class File:
    def on_get(self, req, resp, name):
        reply(resp, name=name)


class Orders:
    def on_post(self, req, resp):
        resp.status = falcon.HTTP_201
        reply(resp, created=True)


class Items:
    def on_get(self, req, resp):
        reply(resp, items=[])


class Item:
    def on_get(self, req, resp, item_id):
        reply(resp, id=item_id)


app = falcon.App(middleware=[Truth()])
app.add_route("/", Index())
app.add_route("/health", Health())
app.add_route("/users/me", Me())
app.add_route("/users/{user_id:int}", User())
app.add_route("/users/{user_id:int}/posts/{pid}", Post())
app.add_route("/files/{name:path}", File())
app.add_route("/orders", Orders())
app.add_route("/api/v1/items", Items())
app.add_route("/api/v1/items/{item_id:int}", Item())


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


if __name__ == "__main__":
    server = make_server("127.0.0.1", int(sys.argv[1]), app, handler_class=Quiet)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        provider.shutdown()
