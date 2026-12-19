# ruleid-next-line: ssrf-python-hint
requests.get(request.args.get("url"))
# ruleid-next-line: ssrf-python-hint
requests.get(request.GET.get("url"))
# Flask values, indexed query/form values, and parsed JSON are request taint.
# ruleid-next-line: ssrf-python-hint
requests.get(request.values.get("url"))
# ruleid-next-line: ssrf-python-hint
requests.get(request.args["url"])
# ruleid-next-line: ssrf-python-hint
requests.get(request.form["url"])
# ruleid-next-line: ssrf-python-hint
requests.get(request.get_json().get("url"))
# ok: ssrf-python-hint
requests.get("https://api.example.test/status")
# Parsing or validating URL syntax does not enforce a destination allowlist.
parsed_url = urllib.parse.urlsplit(request.args.get("url"))
# ruleid-next-line: ssrf-python-hint
requests.get(parsed_url.geturl())
# FastAPI query and route parameters are tainted URL sources.
async def fastapi_proxy(request):
    # ruleid-next-line: ssrf-python-hint
    await requests.get(request.query_params.get("url"))
    # ruleid-next-line: ssrf-python-hint
    await requests.get(request.path_params["url"])
    # ok: ssrf-python-hint
    await requests.get("https://api.example.test/status")

async def async_httpx_proxy(request):
    async with httpx.AsyncClient() as client:
        # ruleid-next-line: ssrf-python-hint
        await client.get(request.query_params.get("url"))
        # ok: ssrf-python-hint
        await client.get("https://api.example.test/status")

async def aiohttp_proxy(request):
    async with aiohttp.ClientSession() as session:
        # ruleid-next-line: ssrf-python-hint
        await session.get(request.args.get("url"))
        # ok: ssrf-python-hint
        await session.get("https://api.example.test/status")

# ruleid-next-line: ssrf-python-hint
await aiohttp.request("GET", request.args.get("url"))

def drf_proxy(request):
    # ruleid-next-line: ssrf-python-hint
    requests.get(request.data.get("url"))
    # ok: ssrf-python-hint
    requests.get("https://api.example.test/status")
