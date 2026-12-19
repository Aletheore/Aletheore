# ruleid-next-line: ssrf-python-hint
requests.get(request.args.get("url"))
# ruleid-next-line: ssrf-python-hint
requests.get(request.GET.get("url"))
# ok: ssrf-python-hint
requests.get("https://api.example.test/status")
# FastAPI query and route parameters are tainted URL sources.
async def fastapi_proxy(request):
    # ruleid-next-line: ssrf-python-hint
    await requests.get(request.query_params.get("url"))
    # ruleid-next-line: ssrf-python-hint
    await requests.get(request.path_params["url"])
    # ok: ssrf-python-hint
    await requests.get("https://api.example.test/status")
