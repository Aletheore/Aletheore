class WidgetsController
  ALLOWED_TYPES = ["Widget", "Gadget"].freeze
  TYPE_MAP = { "widget" => Widget, "gadget" => Gadget }.freeze

  def vulnerable_constantize
    # ruleid: ruby-constantize-request
    params[:type].constantize.new
  end

  def vulnerable_safe_constantize
    type = params[:type]
    # ruleid: ruby-constantize-request
    type.safe_constantize
  end

  def vulnerable_object_const_get
    name = params[:klass]
    # ruleid: ruby-constantize-request
    Object.const_get(name)
  end

  def vulnerable_module_const_get
    # ruleid: ruby-constantize-request
    MyNamespace.const_get(request.params["model"])
  end

  def vulnerable_request_headers
    # ruleid: ruby-constantize-request
    request.headers["X-Model"].constantize
  end

  def safe_allowlist_if
    type = params[:type]
    if ALLOWED_TYPES.include?(type)
      # ok: ruby-constantize-request
      type.constantize.new
    end
  end

  def safe_allowlist_guard
    name = params[:klass]
    return unless ALLOWED_TYPES.include?(name)

    # ok: ruby-constantize-request
    Object.const_get(name)
  end

  def safe_allowlist_raise_guard
    type = params[:type]
    raise unless %w[Widget Gadget].include?(type)

    # ok: ruby-constantize-request
    type.constantize
  end

  def safe_allowlist_unless_return_block
    type = params[:type]
    unless ALLOWED_TYPES.include?(type)
      return
    end

    # ok: ruby-constantize-request
    type.constantize
  end

  def safe_allowlist_inline_and
    type = params[:type]
    # ok: ruby-constantize-request
    ALLOWED_TYPES.include?(type) && type.constantize
  end

  def safe_request_host
    # ok: ruby-constantize-request
    request.host.constantize
  end

  def safe_map_lookup
    # ok: ruby-constantize-request
    TYPE_MAP[params[:type]]
  end

  def safe_allowlist_hash_constantize
    # ok: ruby-constantize-request
    TYPE_MAP[params[:type]].constantize
  end

  def safe_allowlist_fetch_const_get
    # ok: ruby-constantize-request
    Object.const_get(TYPE_MAP.fetch(params[:type]))
  end

  def safe_constant_name
    # ok: ruby-constantize-request
    "Widget".constantize
  end
end
