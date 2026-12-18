# ruleid-next-line: path-traversal-python-hint
open(request.args.get("path"))
# ok: path-traversal-python-hint
open("/srv/data/report.txt")
