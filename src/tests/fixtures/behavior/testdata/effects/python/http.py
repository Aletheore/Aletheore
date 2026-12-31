import requests
def f(client):
    requests.post("https://x.io/pay", timeout=5)  # effect: POST /pay
    client.post("job")  # not an effect
