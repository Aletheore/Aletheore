from flask import Flask

app = Flask(__name__)


@app.route("/files/<path:name>")
def flask_download(name):
    return open(name, "rb").read()  # ruleid: path-traversal-python-hint


@app.route("/async-files/<path:name>")
async def flask_async_download(name):
    return open(name, "rb").read()  # ruleid: path-traversal-python-hint


@app.route("/files-by-kwargs/<path:name>")
def flask_kwargs_download(**kwargs):
    return open(kwargs["name"], "rb").read()  # ruleid: path-traversal-python-hint


@app.get("/files-by-async-kwargs/<path:name>")
async def flask_async_kwargs_download(**kwargs):
    return open(kwargs.get("name", "safe.txt"), "rb").read()  # ruleid: path-traversal-python-hint


@app.get("/files/{name}")
async def fastapi_download(name: str):
    return open(name, "rb").read()  # ruleid: path-traversal-python-hint


def django_download(request, name):
    return open(name, "rb").read()  # ruleid: path-traversal-python-hint


def django_kwargs_download(request, **kwargs):
    return open(kwargs["name"], "rb").read()  # ruleid: path-traversal-python-hint


def read_helper(path):
    return open(path, "rb").read()  # ok: path-traversal-python-hint
