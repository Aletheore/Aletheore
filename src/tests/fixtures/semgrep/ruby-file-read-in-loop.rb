matches.each do |match|
  contents = File.read(match.path) # ruleid: ruby-file-read-in-loop
  process(contents)
end

paths.each do |path|
  require_relative(path) # ruleid: ruby-file-read-in-loop
end

contents = File.read(path)
matches.each do |match|
  process(contents, match)
end
