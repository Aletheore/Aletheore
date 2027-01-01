@app.get("/example")
def handleRequest(request):
    response = requests.get(url)  # ruleid: python-request-handler-outbound-call-no-timeout
    return response
