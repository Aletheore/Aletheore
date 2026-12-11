import asyncio
import os
import signal
import sys

import tornado.web
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.tornado import TornadoInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(resource=Resource.create({"service.name": "otel-map-tornado"}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=os.environ["OTEL_COLLECTOR"] + "/v1/traces")))
trace.set_tracer_provider(provider)
TornadoInstrumentor().instrument()


class Base(tornado.web.RequestHandler):
    """Ground truth: Tornado builds this handler from the rule it matched, with that rule's kwargs."""

    def initialize(self, pattern):
        self.pattern = pattern

    def prepare(self):
        verb = self.request.method.lower()
        implemented = getattr(type(self), verb, None) is not getattr(tornado.web.RequestHandler, verb, None)
        if implemented:  # an unimplemented verb is answered 405 by Tornado itself
            self.set_header("X-Truth-Route", self.pattern)
            self.set_header("X-Truth-Handler", type(self).__name__)  # the scanner names a Tornado route by its handler class
            self.set_header("X-Truth-File", "app.py")


class Index(Base):
    def get(self):
        self.write({"ok": True})


class Health(Base):
    def get(self):
        self.write({"ok": True})


class Me(Base):
    def get(self):
        self.write({"me": True})


class User(Base):
    def get(self, user_id):
        self.write({"id": user_id})


class Post(Base):
    def get(self, uid, pid):
        self.write({"uid": uid, "pid": pid})

    def delete(self, uid, pid):
        self.write({"uid": uid, "pid": pid})


class File(Base):
    def get(self, name):
        self.write({"name": name})


class Orders(Base):
    def post(self):
        self.set_status(201)
        self.write({"created": True})


class Items(Base):
    def get(self):
        self.write({"items": []})


class Item(Base):
    def get(self, item_id):
        self.write({"id": item_id})


def rule(pattern, handler):
    return (pattern, handler, {"pattern": pattern})


app = tornado.web.Application(
    [
        rule(r"/", Index),
        rule(r"/health", Health),
        rule(r"/users/me", Me),
        rule(r"/users/(\d+)", User),
        rule(r"/users/([^/]+)/posts/([^/]+)", Post),
        rule(r"/files/(.*)", File),
        rule(r"/orders", Orders),
        rule(r"/api/v1/items", Items),
        rule(r"/api/v1/items/(\d+)", Item),
    ]
)


async def main():
    app.listen(int(sys.argv[1]), address="127.0.0.1")
    stop = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGINT, stop.set)
    await stop.wait()
    provider.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
