# ruleid-next-line: path-traversal-python-hint
open(request.GET.get("path"))
# ok: path-traversal-python-hint
open("/srv/data/report.txt")
