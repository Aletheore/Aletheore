# Fixture for ruby-marshal-load-untrusted. Lines marked `# ruleid:` must be
# reported; `# ok:` lines must stay silent.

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
  # ruleid: ruby-marshal-load-untrusted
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
