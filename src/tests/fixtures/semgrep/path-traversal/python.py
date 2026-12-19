# ruleid-next-line: path-traversal-python-hint
open(request.GET.get("path"))
# ok: path-traversal-python-hint
open("/srv/data/report.txt")
# FastAPI query and route parameters remain untrusted file paths.
async def fastapi_download(request):
    # ruleid-next-line: path-traversal-python-hint
    open(request.query_params.get("file"))
    # ruleid-next-line: path-traversal-python-hint
    open(request.path_params["file"])
    # ok: path-traversal-python-hint
    open("/srv/data/report.txt")
