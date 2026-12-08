import os
import sys

import uvicorn
from fastapi import APIRouter, FastAPI, Request
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

app = FastAPI()
api = APIRouter(prefix="/api/v1")


@app.get("/")
def index():
    return {"ok": True}


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/users/me")
def me():
    return {"me": True}


@app.get("/users/{user_id}")
def get_user(user_id: int):
    return {"id": user_id}


@app.api_route("/users/{user_id}/posts/{post_id}", methods=["GET", "DELETE"])
def user_post(user_id: str, post_id: str):
    return {"user": user_id, "post": post_id}


@app.get("/files/{name:path}")
def get_file(name: str):
    return {"name": name}


@app.post("/orders", status_code=201)
def create_order():
    return {"created": True}


@api.get("/items")
def list_items():
    return {"items": []}


@api.get("/items/{item_id}")
def get_item(item_id: int):
    return {"id": item_id}


app.include_router(api)


@app.middleware("http")
async def stamp(request: Request, call_next):
    response = await call_next(request)
    route = request.scope.get("route")
    if route is not None and response.status_code != 405:  # a partial match that failed on method served nothing
        response.headers["X-Truth-Route"] = route.path
        response.headers["X-Truth-Handler"] = route.endpoint.__name__
        response.headers["X-Truth-File"] = "app.py"
    return response


provider = TracerProvider(resource=Resource.create({"service.name": "otel-map-fastapi"}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=os.environ["OTEL_COLLECTOR"] + "/v1/traces")))
trace.set_tracer_provider(provider)
FastAPIInstrumentor.instrument_app(app)

if __name__ == "__main__":
    try:
        uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
    finally:
        provider.shutdown()
