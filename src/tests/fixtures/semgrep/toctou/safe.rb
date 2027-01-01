if File.exist?(marker) # ok: ruby-toctou-path-hint
  return File.read(path)
end
return File.read(path) # ok: ruby-toctou-path-hint
