require "bundler/setup"
require "sinatra/base"
require "json"
require "opentelemetry/sdk"
require "opentelemetry/exporter/otlp"
require "opentelemetry/instrumentation/rack"
require "opentelemetry/instrumentation/sinatra"

ENV["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"] = ENV.fetch("OTEL_COLLECTOR") + "/v1/traces"
OpenTelemetry::SDK.configure do |c|
  c.service_name = "otel-map-sinatra"
  c.use "OpenTelemetry::Instrumentation::Rack"
  c.use "OpenTelemetry::Instrumentation::Sinatra"
end
at_exit { OpenTelemetry.tracer_provider.shutdown }

class App < Sinatra::Base
  set :host_authorization, { permitted_hosts: [] }
  set :logging, false

  # Ground truth from Sinatra's own router: the pattern it matched for this request.
  after do
    route = env["sinatra.route"]
    if route && response.status != 404
      headers["X-Truth-Route"] = route.split(" ", 2)[1]
      headers["X-Truth-File"] = "app.rb"
    end
  end

  get("/") { json_body(ok: true) }
  get("/health") { json_body(ok: true) }
  get("/users/me") { json_body(me: true) }
  get("/users/:id") { json_body(id: params[:id]) }
  get("/users/:uid/posts/:pid") { json_body(user: params[:uid], post: params[:pid]) }
  delete("/users/:uid/posts/:pid") { json_body(user: params[:uid], post: params[:pid]) }
  get("/files/*") { json_body(name: params[:splat].first) }
  post("/orders") { status 201; json_body(created: true) }
  get("/api/v1/items") { json_body(items: []) }
  get("/api/v1/items/:id") { json_body(id: params[:id]) }

  helpers do
    def json_body(obj)
      content_type :json
      obj.to_json
    end
  end
end
