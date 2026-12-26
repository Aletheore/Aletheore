# ruleid-next-line: path-traversal-ruby-hint
File.read(params[:path])
# ok: path-traversal-ruby-hint
File.read("/srv/data/report.txt")

root = "/srv/data"
candidate = File.join(root, params[:path])
if File.realpath(candidate).start_with?(File.realpath(root) + File::SEPARATOR)
  # ok: path-traversal-ruby-hint
  File.read(candidate)
end
