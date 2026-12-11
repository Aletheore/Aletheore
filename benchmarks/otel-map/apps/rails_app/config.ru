require "bundler/setup"
require "action_controller/railtie"
require "opentelemetry/sdk"
require "opentelemetry/exporter/otlp"
require "opentelemetry/instrumentation/rack"
require "opentelemetry/instrumentation/action_pack"

ENV["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"] = ENV.fetch("OTEL_COLLECTOR") + "/v1/traces"
OpenTelemetry::SDK.configure do |c|
  c.service_name = "otel-map-rails"
  c.use "OpenTelemetry::Instrumentation::Rack"
  c.use "OpenTelemetry::Instrumentation::ActionPack"
end
at_exit { OpenTelemetry.tracer_provider.shutdown }

class OtelMapApp < Rails::Application
  config.eager_load = false
  config.logger = Logger.new(nil)
  config.secret_key_base = "x" * 64
  config.hosts.clear
  config.api_only = true
end

class ApplicationController < ActionController::API
  # Ground truth from Rails' own router: the matched route pattern and action.
  before_action do
    pattern = request.route_uri_pattern
    response.set_header("X-Truth-Route", pattern.to_s.sub("(.:format)", ""))
    response.set_header("X-Truth-Handler", action_name)
    response.set_header("X-Truth-File", "config.ru")
  end
end

class PagesController < ApplicationController
  def index = render(json: { ok: true })
  def health = render(json: { ok: true })
  def file = render(json: { name: params[:name] })
end

class UsersController < ApplicationController
  def me = render(json: { me: true })
  def show = render(json: { id: params[:id] })
  def post = render(json: { user: params[:uid], post: params[:pid] })
end

class OrdersController < ApplicationController
  def create = render(json: { created: true }, status: 201)
end

module Api
  module V1
    class ItemsController < ApplicationController
      def index = render(json: { items: [] })
      def show = render(json: { id: params[:id] })
    end
  end
end

Rails.application.initialize!
load File.expand_path("config/routes.rb", __dir__)
run Rails.application
