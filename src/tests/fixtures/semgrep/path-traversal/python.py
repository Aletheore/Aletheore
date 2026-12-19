# ruleid-next-line: path-traversal-python-hint
open(request.GET.get("path"))
# ok: path-traversal-python-hint
open("/srv/data/report.txt")
from werkzeug.utils import safe_join
safe_download_path = safe_join("/srv/data", request.args.get("path"))
# ok: path-traversal-python-hint
open(safe_download_path)
django_download_path = django.utils._os.safe_join("/srv/data", request.GET.get("path"))
# ok: path-traversal-python-hint
open(django_download_path)
# FastAPI query and route parameters remain untrusted file paths.
async def fastapi_download(request):
    # ruleid-next-line: path-traversal-python-hint
    open(request.query_params.get("file"))
    # ruleid-next-line: path-traversal-python-hint
    open(request.path_params["file"])
    # ok: path-traversal-python-hint
    open("/srv/data/report.txt")
