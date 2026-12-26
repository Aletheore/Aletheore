import httpx
import requests


def disabled(url):
    return requests.get(url, verify=False)  # ruleid: python-tls-verification-disabled


def client_with_disabled_verification():
    return httpx.AsyncClient(verify=False)  # ruleid: python-tls-verification-disabled


def unsafe_connector():
    return aiohttp.TCPConnector(ssl=False)  # ruleid: python-tls-verification-disabled


def disabled_session(session):
    session.verify = False  # ruleid: python-tls-verification-disabled


def verified(url):
    return requests.get(url, verify=True)  # ok: python-tls-verification-disabled
