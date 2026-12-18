# ruleid-next-line: path-traversal-ruby-hint
File.read(params[:path])
# ok: path-traversal-ruby-hint
File.read("/srv/data/report.txt")
