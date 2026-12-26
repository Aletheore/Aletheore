import os
import sys

from aiohttp import web
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.aiohttp_server import AioHttpServerInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(resource=Resource.create({"service.name": "otel-map-aiohttp"}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=os.environ["OTEL_COLLECTOR"] + "/v1/traces")))
trace.set_tracer_provider(provider)
AioHttpServerInstrumentor().instrument()

routes = web.RouteTableDef()


@routes.get("/")
async def index(request):
    return web.json_response({"ok": True})


@routes.get("/health")
async def health(request):
    return web.json_response({"ok": True})


@routes.get("/users/me")
async def me(request):
    return web.json_response({"me": True})


@routes.get(r"/users/{user_id:\d+}")
async def get_user(request):
    return web.json_response({"id": request.match_info["user_id"]})


@routes.get("/users/{uid}/posts/{pid}")
@routes.delete("/users/{uid}/posts/{pid}")
async def user_post(request):
    return web.json_response(dict(request.match_info))


@routes.get("/files/{name:.*}")
async def get_file(request):
    return web.json_response({"name": request.match_info["name"]})


@routes.post("/orders")
async def create_order(request):
    return web.json_response({"created": True}, status=201)


api = web.RouteTableDef()


@api.get("/items")
async def list_items(request):
    return web.json_response({"items": []})


@api.get(r"/items/{item_id:\d+}")
async def get_item(request):
    return web.json_response({"id": request.match_info["item_id"]})


@web.middleware
async def stamp(request, handler):
    response = await handler(request)
    info = request.match_info
    if info.http_exception is None:  # aiohttp itself found no route, or the method was not allowed
        response.headers["X-Truth-Route"] = info.route.resource.canonical
        response.headers["X-Truth-Handler"] = info.handler.__name__
        response.headers["X-Truth-File"] = "app.py"
    return response


app = web.Application(middlewares=[stamp])
app.add_routes(routes)
sub = web.Application()
sub.add_routes(api)
app.add_subapp("/api/v1", sub)

if __name__ == "__main__":
    try:
        web.run_app(app, host="127.0.0.1", port=int(sys.argv[1]), print=None, handle_signals=True)
    finally:
        provider.shutdown()
