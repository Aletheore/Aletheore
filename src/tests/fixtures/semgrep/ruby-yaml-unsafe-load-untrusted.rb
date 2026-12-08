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
