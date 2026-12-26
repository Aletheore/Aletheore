import os
import secrets
import sys

import django
from django.conf import settings
from django.core.management import execute_from_command_line

if not settings.configured:
    settings.configure(
        DEBUG=False, ALLOWED_HOSTS=["*"], ROOT_URLCONF="urls", SECRET_KEY=secrets.token_hex(16),
        MIDDLEWARE=["app.TruthMiddleware"],
    )


class TruthMiddleware:
    """Ground truth from Django's own resolver: the matched route and view."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        truth = getattr(request, "truth", None)
        if truth:
            response["X-Truth-Route"] = "/" + truth[0].lstrip("/")
            response["X-Truth-Handler"] = truth[1]
            response["X-Truth-File"] = "app.py"
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        request.truth = (request.resolver_match.route, view_func.__name__)
        return None


if __name__ == "__main__":
    django.setup()
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.django import DjangoInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": "otel-map-django"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=os.environ["OTEL_COLLECTOR"] + "/v1/traces")))
    trace.set_tracer_provider(provider)
    DjangoInstrumentor().instrument()
    try:
        execute_from_command_line(["app.py", "runserver", f"127.0.0.1:{sys.argv[1]}", "--noreload"])
    finally:
        provider.shutdown()
