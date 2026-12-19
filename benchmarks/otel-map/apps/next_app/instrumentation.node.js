import { NodeTracerProvider, BatchSpanProcessor } from "@opentelemetry/sdk-trace-node";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-http";
import { resourceFromAttributes } from "@opentelemetry/resources";

// Next.js emits its own server spans (with http.route); this only registers the provider that exports them.
const provider = new NodeTracerProvider({
  resource: resourceFromAttributes({ "service.name": "otel-map-next" }),
  spanProcessors: [new BatchSpanProcessor(new OTLPTraceExporter({ url: process.env.OTEL_COLLECTOR + "/v1/traces" }))],
});
provider.register();
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => provider.shutdown().finally(() => process.exit(0)));
}
