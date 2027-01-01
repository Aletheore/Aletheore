if File.exist?(path) # ruleid: ruby-toctou-path-hint
  return File.read(path)
end
