import requests
import urllib.request


def unbounded(url):
    return requests.get(url)  # ruleid: python-http-no-timeout


def bounded_before_other_kwargs(url):
    return requests.get(url, timeout=5, headers={"Accept": "application/json"})  # ok: python-http-no-timeout


def bounded_after_other_kwargs(url):
    return requests.post(url, json={"value": 1}, timeout=(2, 5))  # ok: python-http-no-timeout


def unbounded_delete(url):
    return requests.delete(url)  # ruleid: python-http-no-timeout


def unbounded_urlopen(url):
    return urllib.request.urlopen(url)  # ruleid: python-http-no-timeout


def bounded_urlopen(url):
    return urllib.request.urlopen(url, timeout=5)  # ok: python-http-no-timeout
