const { NodeTracerProvider, BatchSpanProcessor } = require("@opentelemetry/sdk-trace-node");
const { OTLPTraceExporter } = require("@opentelemetry/exporter-trace-otlp-http");
const { registerInstrumentations } = require("@opentelemetry/instrumentation");
const { HttpInstrumentation } = require("@opentelemetry/instrumentation-http");
const { ExpressInstrumentation } = require("@opentelemetry/instrumentation-express");
const { Resource } = require("@opentelemetry/resources");

const provider = new NodeTracerProvider({
  resource: new Resource({ "service.name": "otel-map-express" }),
  spanProcessors: [new BatchSpanProcessor(new OTLPTraceExporter({ url: process.env.OTEL_COLLECTOR + "/v1/traces" }))],
});
provider.register();
registerInstrumentations({ instrumentations: [new HttpInstrumentation(), new ExpressInstrumentation()] });
for (const sig of ["SIGTERM", "SIGINT"]) process.on(sig, () => provider.shutdown().then(() => process.exit(0)));
module.exports = provider;
