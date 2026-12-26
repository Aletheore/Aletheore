# Fixture for ruby-marshal-load-untrusted: untrusted inputs must be
# reported, while safe or literal-path inputs must stay silent.

def load_from_params
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(params[:payload])
end

def restore_from_request
  # ruleid: ruby-marshal-load-untrusted
  Marshal.restore(request.body.read)
end

def load_from_cookies
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(cookies[:remember])
end

def load_from_a_file
  # ok: ruby-marshal-load-untrusted
  Marshal.load(File.read("/tmp/import.bin"))
end

def load_a_literal
  # ok: ruby-marshal-load-untrusted
  Marshal.load("\x04\bI\"\x06foo")
end

def load_our_own_dump
  payload = { user: "ana" }
  # ok: ruby-marshal-load-untrusted
  Marshal.load(Marshal.dump(payload))
end

def load_a_constant
  CACHED = Marshal.dump({ ok: true })
  # ok: ruby-marshal-load-untrusted
  Marshal.load(CACHED)
end

def load_through_the_top_level_constant
  # ruleid: ruby-marshal-load-untrusted
  ::Marshal.load(params[:qualified])
end

def load_from_io_read
  # ok: ruby-marshal-load-untrusted
  Marshal.load(IO.read("/tmp/import.bin"))
end

def load_from_a_file_new_read
  # ok: ruby-marshal-load-untrusted
  Marshal.load(File.new("/tmp/import.bin").read)
end

def load_from_stdin
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load($stdin.read)
end

def load_with_a_block
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(params[:payload]) { |obj| obj }
end

def load_a_binary_file
  # ok: ruby-marshal-load-untrusted
  Marshal.load(File.binread("imported.bin"))
end
def load_from_the_environment
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(ENV['PAYLOAD'])
end

def load_from_argv
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(ARGV[0])
end

def load_from_stdin_gets
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(STDIN.gets)
end

def load_from_template_read
  template = File.open("template.bin")
  # ok: ruby-marshal-load-untrusted
  Marshal.load(template.read)
end

def load_from_a_file_opened_in_a_block
  # ruleid: ruby-marshal-load-untrusted
  File.open(params[:f]) { |fh| Marshal.load(fh.read) }
end

def load_from_a_binary_file_opened_in_a_block
  # ruleid: ruby-marshal-load-untrusted
  File.open(params[:f], "rb") { |fh| Marshal.load(fh.read) }
end

def load_the_file_opened_in_a_block
  # ruleid: ruby-marshal-load-untrusted
  File.open(params[:f]) { |fh| Marshal.load(fh) }
end

def load_from_a_file_opened_in_a_do_block
  File.open(params[:f]) do |fh|
    data = fh.read(1024)
    # ruleid: ruby-marshal-load-untrusted
    Marshal.load(data)
  end
end

def load_from_kernel_open_in_a_block
  # ruleid: ruby-marshal-load-untrusted
  open(params[:f]) { |fh| Marshal.load(fh.read) }
end

def load_from_a_literal_path_opened_in_a_block
  # ok: ruby-marshal-load-untrusted
  File.open("config.bin") { |fh| Marshal.load(fh.read) }
end

def load_a_literal_path_file_opened_in_a_block
  # ok: ruby-marshal-load-untrusted
  File.open("config.bin", "rb") { |fh| Marshal.load(fh) }
end

def load_from_kernel_open_of_a_literal_path_in_a_block
  # ok: ruby-marshal-load-untrusted
  open("config.bin") { |fh| Marshal.load(fh.read) }
end

def load_another_file_inside_a_block
  File.open(params[:f]) do |fh|
    other = File.open("x.bin").read
    # ok: ruby-marshal-load-untrusted
    Marshal.load(other)
  end
end

def load_from_an_interpolated_path_opened_in_a_block
  # ruleid: ruby-marshal-load-untrusted
  File.open("#{params[:dir]}/data") { |fh| Marshal.load(fh) }
end

def load_from_the_top_level_file_constant_in_a_block
  # ruleid: ruby-marshal-load-untrusted
  ::File.open(params[:f]) { |fh| Marshal.load(fh.read) }
end

def load_a_top_level_file_constant_literal_path_in_a_block
  # ok: ruby-marshal-load-untrusted
  ::File.open("config.bin") { |fh| Marshal.load(fh) }
end

def load_a_request_file_inside_a_literal_file_block(path)
  File.open("safe.bin") do |fh|
    # ruleid: ruby-marshal-load-untrusted
    File.open(path) { |fh| Marshal.load(fh) }
  end
end

def load_a_top_level_request_file_inside_a_literal_file_block
  File.open('config.bin') do |fh|
    # ruleid: ruby-marshal-load-untrusted
    ::File.open(params[:f]) { |fh| Marshal.load(fh.read) }
  end
end

def load_from_the_top_level_file_constant_in_a_do_block_with_a_mode
  ::File.open(params[:f], "rb") do |fh|
    # ruleid: ruby-marshal-load-untrusted
    Marshal.load(fh.read)
  end
end

def load_a_block_parameter_that_shadows_the_file(path)
  File.open(path) do |fh|
    # ok: ruby-marshal-load-untrusted
    [1].each { |fh| Marshal.load(fh) }
  end
end

def load_from_io_read_of_a_request_path
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(IO.read(params[:f]))
end

def load_from_binread_of_a_request_path
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(File.binread(params[:f]))
end

def load_from_stdin_read_with_length
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(STDIN.read(1024))
end

def load_from_stdin_read
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(STDIN.read)
end

def load_from_stdin_gets_global
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load($stdin.gets)
end

def load_from_argf_read
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(ARGF.read)
end

def load_from_argf_gets
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(ARGF.gets)
end

def load_from_bare_gets
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(gets)
end

def load_a_local_holding_trusted_data
  # ok: ruby-marshal-load-untrusted
  gets = File.read("trusted.bin")
  Marshal.load(gets)
end

def takes_a_named_readline(readline)
  # ok: ruby-marshal-load-untrusted
  Marshal.load(readline)
end

def takes_a_named_gets(gets)
  # ok: ruby-marshal-load-untrusted
  Marshal.load(gets)
end

def load_from_bare_gets_with_argument
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(gets(nil))
end

def load_from_bare_readline
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(readline)
end

def load_from_stdin_gets_with_argument
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load($stdin.gets("\n"))
end

def load_from_stdin_gets_with_options
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(STDIN.gets(chomp: true))
end

def load_a_local_assigned_with_or_equals
  gets ||= File.read("x")
  # ok: ruby-marshal-load-untrusted
  Marshal.load(gets)
end

def takes_a_splat_gets(*gets)
  # ok: ruby-marshal-load-untrusted
  Marshal.load(gets)
end

def takes_a_trailing_splat_gets(prefix, *gets)
  # ok: ruby-marshal-load-untrusted
  Marshal.load(gets)
end

def takes_a_splat_readline(*readline)
  # ok: ruby-marshal-load-untrusted
  Marshal.load(readline)
end

def load_gets_before_later_assignment
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(gets)
  gets = "x"
end

def load_through_local_variable
  data = params[:payload]
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(data)
end

def restore_from_dynamic_file_via_local(path)
  raw = File.read(path)
  # ruleid: ruby-marshal-load-untrusted
  Marshal.restore(raw)
end

def load_base64_decoded_params
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(Base64.decode64(params[:x]))
end

def load_interpolated_params
  payload = "#{params[:x]}"
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(payload)
end

def method_a
  data = params[:x]
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(data)
end

def method_b
  data = "safe"
  # ok: ruby-marshal-load-untrusted
  Marshal.load(data)
end

def load_bundled_config_file
  raw = File.read("config.bin")
  # ok: ruby-marshal-load-untrusted
  Marshal.load(raw)
end

def load_block_parameter_named_gets(items)
  # ok: ruby-marshal-load-untrusted
  items.each { |gets| Marshal.load(gets) }
end

def load_lambda_parameter_named_gets
  # ok: ruby-marshal-load-untrusted
  f = ->(gets) { Marshal.load(gets) }
end

# ok: ruby-marshal-load-untrusted
def run(readline); Marshal.load(readline); end

def load_block_parameter_named_readline(items)
  # ok: ruby-marshal-load-untrusted
  items.each { |readline| Marshal.load(readline) }
end

def load_lambda_parameter_named_readline
  # ok: ruby-marshal-load-untrusted
  f = ->(readline) { Marshal.load(readline) }
end

def load_do_block_parameter_named_gets(items)
  items.each do |gets|
    # ok: ruby-marshal-load-untrusted
    Marshal.load(gets)
  end
end

def load_second_block_parameter_named_gets(items)
  # ok: ruby-marshal-load-untrusted
  items.each_with_index { |i, gets| Marshal.load(gets) }
end

def load_first_of_two_block_parameters_named_readline(pairs)
  # ok: ruby-marshal-load-untrusted
  pairs.each { |readline, i| Marshal.load(readline) }
end

def load_lambda_block_parameter_named_gets
  # ok: ruby-marshal-load-untrusted
  f = lambda { |gets| Marshal.load(gets) }
end

def load_lambda_with_two_parameters_named_readline
  # ok: ruby-marshal-load-untrusted
  f = ->(x, readline) { Marshal.load(readline) }
end

def load_bare_gets_inside_a_block(items)
  # ruleid: ruby-marshal-load-untrusted
  items.each { |x| Marshal.load(gets) }
end

def load_bare_readline_inside_a_lambda
  # ruleid: ruby-marshal-load-untrusted
  f = ->(x) { Marshal.load(readline) }
end

def load_bare_gets_after_a_block_that_named_it(items)
  items.each { |gets| puts gets }
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(gets)
end

def load_bare_readline_after_a_lambda_that_named_it
  f = ->(readline) { readline }
  # ruleid: ruby-marshal-load-untrusted
  Marshal.load(readline)
end
def load_splat_block_parameter_named_gets(items)
  # ok: ruby-marshal-load-untrusted
  items.each { |*gets| Marshal.load(gets) }
end

def load_splat_lambda_parameter_named_readline
  # ok: ruby-marshal-load-untrusted
  f = ->(x, *readline) { Marshal.load(readline) }
end

def load_do_lambda_parameter_named_gets
  # ok: ruby-marshal-load-untrusted
  f = ->(gets) do Marshal.load(gets) end
end

def load_block_parameter_named_gets_with_a_default(items)
  # ok: ruby-marshal-load-untrusted
  items.each { |gets = nil| Marshal.load(gets) }
end
def load_splat_lambda_parameter_named_gets
  # ok: ruby-marshal-load-untrusted
  f = ->(*gets) { Marshal.load(gets) }
end

def load_splat_block_parameter_named_readline(items)
  # ok: ruby-marshal-load-untrusted
  items.each { |x, *readline| Marshal.load(readline) }
end
def load_lambda_parameter_named_gets_with_a_default
  # ok: ruby-marshal-load-untrusted
  f = ->(gets = nil) { Marshal.load(gets) }
end

def load_lambda_do_block_parameter_named_gets
  # ok: ruby-marshal-load-untrusted
  f = lambda do |gets| Marshal.load(gets) end
end

def load_proc_parameter_named_readline
  # ok: ruby-marshal-load-untrusted
  f = proc { |readline| Marshal.load(readline) }
end

def load_do_lambda_parameter_named_gets_with_a_default
  # ok: ruby-marshal-load-untrusted
  f = ->(x, gets = 1) do Marshal.load(gets) end
end
def load_from_a_request_file_opened_with_kernel_open
  Kernel.open(params[:f]) do |fh|
    # ruleid: ruby-marshal-load-untrusted
    Marshal.load(fh.read)
  end
end

def load_from_a_request_file_opened_with_top_level_kernel_open
  # ruleid: ruby-marshal-load-untrusted
  ::Kernel.open(params[:f]) { |fh| Marshal.load(fh) }
end

def load_from_a_file_descriptor_from_the_request
  IO.open(params[:fd].to_i) do |io|
    # ruleid: ruby-marshal-load-untrusted
    Marshal.load(io.read)
  end
end

def load_from_a_bundled_file_opened_with_kernel_open
  Kernel.open("cache.bin") do |fh|
    # ok: ruby-marshal-load-untrusted
    Marshal.load(fh.read)
  end
end
