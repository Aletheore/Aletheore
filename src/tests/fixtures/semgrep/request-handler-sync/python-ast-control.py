@app.get("/example")
def handleRequest(request):
    response = requests.get(url, timeout=5)
    return response
