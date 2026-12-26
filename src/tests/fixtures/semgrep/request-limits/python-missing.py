# ruleid: request-size-limit-not-obvious
from flask import Flask, request
app = Flask(__name__)
def upload():
    return request.get_data()

@app.post("/upload")
def upload_route():
    return request.get_data()
