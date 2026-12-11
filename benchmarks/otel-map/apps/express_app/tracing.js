const { NodeTracerProvider, BatchSpanProcessor } = require("@opentelemetry/sdk-trace-node");
const { OTLPTraceExporter } = require("@opentelemetry/exporter-trace-otlp-http");
const { registerInstrumentations } = require("@opentelemetry/instrumentation");
const { HttpInstrumentation } = require("@opentelemetry/instrumentation-http");
const { ExpressInstrumentation } = require("@opentelemetry/instrumentation-express");
const { resourceFromAttributes } = require("@opentelemetry/resources");

const provider = new NodeTracerProvider({
  resource: resourceFromAttributes({ "service.name": "otel-map-express" }),
  spanProcessors: [new BatchSpanProcessor(new OTLPTraceExporter({ url: process.env.OTEL_COLLECTOR + "/v1/traces" }))],
});
provider.register();
// OTEL_MAP_HTTP_ONLY=1 models a service that only runs the HTTP instrumentation: spans carry no http.route.
const instrumentations = [new HttpInstrumentation()];
if (!process.env.OTEL_MAP_HTTP_ONLY) instrumentations.push(new ExpressInstrumentation());
registerInstrumentations({ instrumentations });
for (const sig of ["SIGTERM", "SIGINT"]) process.on(sig, () => provider.shutdown().then(() => process.exit(0)));
module.exports = provider;
