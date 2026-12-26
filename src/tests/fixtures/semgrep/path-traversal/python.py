# ruleid-next-line: path-traversal-python-hint
open(request.GET.get("path"))
# ok: path-traversal-python-hint
open("/srv/data/report.txt")
# Flask MultiDict, form, and JSON request values are user-controlled paths.
# ruleid-next-line: path-traversal-python-hint
open(request.values.get("path"))
# ruleid-next-line: path-traversal-python-hint
open(request.args["path"])
# ruleid-next-line: path-traversal-python-hint
open(request.form["path"])
# ruleid-next-line: path-traversal-python-hint
open(request.get_json().get("path"))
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

def drf_download(request):
    # ruleid-next-line: path-traversal-python-hint
    open(request.data.get("path"))
    # ok: path-traversal-python-hint
    open("/srv/data/report.txt")

from pathlib import Path
import pathlib

def pathlib_download(request):
    # ruleid-next-line: path-traversal-python-hint
    Path(request.data.get("path")).open()
    # ok: path-traversal-python-hint
    pathlib.Path("/srv/data/report.txt").open()

# A bare commonpath result does not enforce containment.
import os
root = "/srv/data"
unchecked_path = os.path.commonpath([root, request.args.get("path")])
# ruleid-next-line: path-traversal-python-hint
open(unchecked_path)

# A lexical commonpath check is not a sanitizer: unresolved `..` components
# can still escape the intended directory.
candidate = request.args.get("path")
if os.path.commonpath([root, candidate]) == root:
    # ruleid-next-line: path-traversal-python-hint
    open(candidate)

# A resolved path followed by relative_to is an explicit containment proof.
safe_relative = Path(root).resolve().joinpath(request.args.get("path")).resolve().relative_to(Path(root).resolve())
# ok: path-traversal-python-hint
open(safe_relative)

# A resolved candidate compared with the resolved root also proves containment.
resolved_root = Path(root).resolve()
resolved_candidate = (resolved_root / request.args.get("path")).resolve()
if os.path.commonpath([str(resolved_root), str(resolved_candidate)]) == str(resolved_root):
    # ok: path-traversal-python-hint
    open(resolved_candidate)
