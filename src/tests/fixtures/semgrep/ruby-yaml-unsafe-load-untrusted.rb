# Fixture for ruby-yaml-unsafe-load-untrusted and ruby-yaml-load-untrusted.
# Expected findings are labeled with comments; negative examples stay silent
# for every rule in the file.

def unsafe_load_from_params
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(params[:config])
end

def psych_unsafe_load_from_request
  # ruleid: ruby-yaml-unsafe-load-untrusted
  Psych.unsafe_load(request.body.read)
end

def unsafe_load_from_cookies
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(cookies[:prefs])
end

def unsafe_load_from_a_file_at_a_request_path
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(File.read(params[:path]))
end

def unsafe_load_through_the_top_level_constant
  # ruleid: ruby-yaml-unsafe-load-untrusted
  ::YAML.unsafe_load(params[:qualified])
end

def unsafe_load_with_keyword_arguments
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(params[:config], filename: "upload.yml")
end

def unsafe_load_from_stdin
  # ruleid: ruby-yaml-unsafe-load-untrusted
  Psych.unsafe_load($stdin.read)
end

def unsafe_load_from_the_environment
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(ENV['CONFIG'])
end

def plain_load_from_params
  # ruleid: ruby-yaml-load-untrusted
  YAML.load(params[:config])
end

def plain_psych_load_from_a_file_at_an_env_path
  # ruleid: ruby-yaml-load-untrusted
  Psych.load(File.read(ENV["IMPORT_PATH"]))
end

def plain_load_from_request
  # ruleid: ruby-yaml-load-untrusted
  ::YAML.load(request.raw_post)
end

def plain_load_file_from_params
  # ruleid: ruby-yaml-load-untrusted
  YAML.load_file(params[:path])
end

def plain_psych_load_file_from_request
  # ruleid: ruby-yaml-load-untrusted
  Psych.load_file(request.path)
end

def plain_load_file_through_the_top_level_constant
  # ruleid: ruby-yaml-load-untrusted
  ::YAML.load_file(params[:qualified_path])
end

def plain_psych_load_file_through_the_top_level_constant
  # ruleid: ruby-yaml-load-untrusted
  ::Psych.load_file(request.path)
end

def plain_load_file_a_literal_path
  # ok: ruby-yaml-load-untrusted
  YAML.load_file("config.yml")
end

def safe_load_from_params
  # ok: ruby-yaml-unsafe-load-untrusted
  # ok: ruby-yaml-load-untrusted
  YAML.safe_load(params[:config])
end

def safe_load_with_permitted_classes
  # ok: ruby-yaml-unsafe-load-untrusted
  # ok: ruby-yaml-load-untrusted
  YAML.safe_load(File.read("/tmp/import.yml"), permitted_classes: [Date])
end

def unsafe_load_a_literal
  # ok: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load("--- :ok\n")
end

def plain_load_a_literal
  # ok: ruby-yaml-load-untrusted
  YAML.load("--- :ok\n")
end

def unsafe_load_our_own_dump
  settings = { theme: "dark" }
  # ok: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(YAML.dump(settings))
end

def unsafe_load_a_constant
  DEFAULTS = YAML.dump({ ok: true })
  # ok: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(DEFAULTS)
end

def unsafe_load_from_request_params
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(request.params[:config])
end

def unsafe_load_from_request_get
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(request.GET["config"])
end

def plain_load_from_request_post
  # ruleid: ruby-yaml-load-untrusted
  YAML.load(request.POST["config"])
end

def unsafe_load_file_from_params
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load_file(params[:p])
end

def psych_unsafe_load_file_from_argv
  # ruleid: ruby-yaml-unsafe-load-untrusted
  ::Psych.unsafe_load_file(ARGV[0])
end

def unsafe_load_from_an_interpolated_path
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(File.read("uploads/#{params[:name]}.yml"))
end

def unsafe_load_a_bundled_config
  # ok: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(File.read("config.yml"))
end

def unsafe_load_a_bundled_config_opened
  # ok: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(File.open("config/settings.yml").read)
end

def plain_load_a_bundled_config
  # ok: ruby-yaml-load-untrusted
  YAML.load(IO.read("config.yml"))
end

def unsafe_load_file_a_literal_path
  # ok: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load_file("config.yml")
end

def unsafe_load_from_some_other_reader
  # Not a source in the list: only the request, files, STDIN, ENV and ARGV are.
  # ok: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(template.read)
end

def unsafe_load_through_a_local_variable
  data = params[:x]
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(data)
end

def unsafe_load_through_two_variables
  body = request.body.read
  config = body
  # ruleid: ruby-yaml-unsafe-load-untrusted
  Psych.unsafe_load(config, filename: "upload.yml")
end

def unsafe_load_file_through_a_variable_path
  path = File.join("uploads", params[:name])
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load_file(path)
end

def unsafe_load_a_variable_read_from_a_variable_path
  path = ENV.fetch("IMPORT_PATH")
  text = File.read(path)
  # ruleid: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(text)
end

def plain_load_through_a_local_variable
  raw = cookies[:prefs]
  # ruleid: ruby-yaml-load-untrusted
  YAML.load(raw)
end

def unsafe_load_a_variable_holding_a_bundled_config
  text = File.read("config.yml")
  # ok: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(text)
end

def unsafe_load_a_variable_overwritten_with_a_literal
  data = params[:x]
  data = "--- :ok\n"
  # ok: ruby-yaml-unsafe-load-untrusted
  YAML.unsafe_load(data)
end

def safe_load_through_a_local_variable
  data = params[:x]
  # ok: ruby-yaml-unsafe-load-untrusted
  # ok: ruby-yaml-load-untrusted
  YAML.safe_load(data)
end

def plain_load_file_path_through_a_variable
  path = params[:path]
  # ruleid: ruby-yaml-load-untrusted
  YAML.load_file(path)
end

def plain_psych_load_file_path_through_two_variables
  raw = request.path
  path = raw
  # ruleid: ruby-yaml-load-untrusted
  Psych.load_file(path)
end

def plain_load_file_variable_overwritten_with_a_literal
  path = params[:path]
  path = "config.yml"
  # ok: ruby-yaml-load-untrusted
  YAML.load_file(path)
end

def unsafe_load_a_file_opened_in_a_do_block
  File.open(params[:f]) do |fh|
    # ruleid: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  end
end

def unsafe_load_a_file_opened_in_binary_mode_in_a_brace_block
  File.open(ENV["IMPORT_PATH"], "rb") { |io|
    # ruleid: ruby-yaml-unsafe-load-untrusted
    Psych.unsafe_load(io)
  }
end

def unsafe_load_a_bundled_config_opened_in_a_block
  File.open("config.yml") do |fh|
    # ok: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  end
end

def unsafe_load_a_literal_inside_a_block_over_a_request_file
  File.open(params[:f]) do |fh|
    # ok: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load("--- :ok\n")
  end
end

def unsafe_load_a_file_at_an_interpolated_path_in_a_block
  File.open("uploads/#{params[:f]}.yml") { |fh|
    # ruleid: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  }
end

def unsafe_load_a_file_opened_with_kernel_open_qualified
  Kernel.open(params[:f]) do |fh|
    # ruleid: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  end
end

def unsafe_load_a_file_opened_with_the_top_level_file_constant
  ::File.open(params[:f]) do |fh|
    # ruleid: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  end
end

def unsafe_load_a_block_with_two_parameters
  File.open(params[:f]) do |fh, _unused|
    # ruleid: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  end
end

def plain_load_a_file_opened_with_kernel_open_in_a_block
  Kernel.open(params[:path]) do |file|
    # ruleid: ruby-yaml-load-untrusted
    YAML.load(file.read)
  end
end

def unsafe_load_a_file_opened_with_file_double_colon_open
  File::open(params[:f]) { |fh|
    # ruleid: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  }
end

def unsafe_load_an_outer_request_file_inside_a_bundled_file_block
  File.open(params[:f]) do |fh|
    File.open("config.yml") do |cfg|
      # ruleid: ruby-yaml-unsafe-load-untrusted
      YAML.unsafe_load(fh.read)
    end
  end
end

def unsafe_load_the_bundled_file_inside_a_request_file_block
  File.open(params[:f]) do |fh|
    File.open("config.yml") do |cfg|
      # ok: ruby-yaml-unsafe-load-untrusted
      YAML.unsafe_load(cfg.read)
    end
  end
end

def unsafe_load_from_uri_open
  URI.open(url) do |io|
    # ok: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(io.read)
  end
end

def unsafe_load_fixed_paths_that_look_unusual
  File.open("data/#backup.yml") do |fh|
    # ok: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  end
  File.open('it\'s.yml') { |fh|
    # ok: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  }
  File.open("a\"b.yml") { |fh|
    # ok: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  }
  File.open(%q{config.yml}) do |fh|
    # ok: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  end
  File.open(("config.yml")) do |fh|
    # ok: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  end
end

def unsafe_load_a_path_with_instance_variable_interpolation
  File.open("uploads/#@name.yml") do |fh|
    # ruleid: ruby-yaml-unsafe-load-untrusted
    YAML.unsafe_load(fh.read)
  end
end
