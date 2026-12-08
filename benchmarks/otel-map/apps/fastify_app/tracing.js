const { NodeTracerProvider, BatchSpanProcessor } = require("@opentelemetry/sdk-trace-node");
const { OTLPTraceExporter } = require("@opentelemetry/exporter-trace-otlp-http");
const { registerInstrumentations } = require("@opentelemetry/instrumentation");
const { HttpInstrumentation } = require("@opentelemetry/instrumentation-http");
const { FastifyInstrumentation } = require("@opentelemetry/instrumentation-fastify");
const { resourceFromAttributes } = require("@opentelemetry/resources");

const provider = new NodeTracerProvider({
  resource: resourceFromAttributes({ "service.name": "otel-map-fastify" }),
  spanProcessors: [new BatchSpanProcessor(new OTLPTraceExporter({ url: process.env.OTEL_COLLECTOR + "/v1/traces" }))],
});
provider.register();
const instrumentations = [new HttpInstrumentation()];
instrumentations.push(new FastifyInstrumentation());
registerInstrumentations({ instrumentations });
process.on("otel-flush", () => provider.shutdown().then(() => process.exit(0)));
module.exports = provider;
