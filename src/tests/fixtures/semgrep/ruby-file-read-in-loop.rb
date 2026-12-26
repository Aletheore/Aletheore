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

paths.each { |path|
  File.read(path) # ruleid: ruby-file-read-in-loop
}

paths.each { File.open(path).read } # ruleid: ruby-file-read-in-loop

while pending
  File.read(next_path) # ruleid: ruby-file-read-in-loop
end

for path in paths
  File.binread(path) # ruleid: ruby-file-read-in-loop
end

3.times do |index|
  File.read(paths[index]) # ruleid: ruby-file-read-in-loop
end

paths.map { |path| require_relative(path) } # ruleid: ruby-file-read-in-loop

paths.map do |path|
  File.read(path) # ruleid: ruby-file-read-in-loop
end

paths.map { File.read(default_path) } # ruleid: ruby-file-read-in-loop

paths.map do
  File.read(default_path) # ruleid: ruby-file-read-in-loop
end

while pending
  process(contents)
end
