import os
import sys

import uvicorn
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.starlette import StarletteInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route


class TruthRoute(Route):
    """Reports the pattern and handler Starlette itself dispatched to. `handle` is reached only after a full match,
    and a method the route does not allow is answered with 405 before anything is stamped."""

    async def handle(self, scope, receive, send):
        if scope["method"] not in self.methods:
            return await super().handle(scope, receive, send)

        async def stamped(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers += [
                    (b"x-truth-route", (scope.get("root_path", "") + self.path).encode()),
                    (b"x-truth-handler", self.endpoint.__name__.encode()),
                    (b"x-truth-file", b"app.py"),
                ]
                message = {**message, "headers": headers}
            await send(message)

        await super().handle(scope, receive, stamped)


async def index(request):
    return JSONResponse({"ok": True})


async def health(request):
    return JSONResponse({"ok": True})


async def me(request):
    return JSONResponse({"me": True})


async def get_user(request):
    return JSONResponse({"id": request.path_params["user_id"]})


async def user_post(request):
    return JSONResponse(dict(request.path_params))


async def get_file(request):
    return JSONResponse({"name": request.path_params["name"]})


async def create_order(request):
    return JSONResponse({"created": True}, status_code=201)


async def list_items(request):
    return JSONResponse({"items": []})


async def get_item(request):
    return JSONResponse({"id": request.path_params["item_id"]})


app = Starlette(
    routes=[
        Route("/", index),
        Route("/health", health),
        Route("/users/me", me),
        Route("/users/{user_id:int}", get_user),
        Route("/users/{uid}/posts/{pid}", user_post, methods=["GET", "DELETE"]),
        Route("/files/{name:path}", get_file),
        Route("/orders", create_order, methods=["POST"]),
        Mount("/api/v1", routes=[Route("/items", list_items), Route("/items/{item_id:int}", get_item)]),
    ]
)

def _stamp_truth(routes):
    """Harness only: make every route report what it dispatched, keeping the routes above plain `Route(...)`."""
    for r in routes:
        if isinstance(r, Mount):
            _stamp_truth(r.routes)
        elif type(r) is Route:
            r.__class__ = TruthRoute


_stamp_truth(app.routes)

provider = TracerProvider(resource=Resource.create({"service.name": "otel-map-starlette"}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=os.environ["OTEL_COLLECTOR"] + "/v1/traces")))
trace.set_tracer_provider(provider)
StarletteInstrumentor.instrument_app(app)

if __name__ == "__main__":
    try:
        uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
    finally:
        provider.shutdown()
