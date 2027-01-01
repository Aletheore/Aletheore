import httpx
import requests
import ssl
import urllib3
from urllib3 import HTTPSConnectionPool, PoolManager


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


def urllib3_unverified_pool():
    return urllib3.PoolManager(cert_reqs=ssl.CERT_NONE)  # ruleid: python-tls-verification-disabled


def urllib3_unverified_https_pool():
    return urllib3.HTTPSConnectionPool("example.test", cert_reqs=ssl.CERT_NONE)  # ruleid: python-tls-verification-disabled


def imported_unverified_pool():
    return PoolManager(cert_reqs=ssl.CERT_NONE)  # ruleid: python-tls-verification-disabled


def imported_unverified_https_pool():
    return HTTPSConnectionPool("example.test", cert_reqs=ssl.CERT_NONE)  # ruleid: python-tls-verification-disabled


def unverified_ssl_context():
    return ssl._create_unverified_context()  # ruleid: python-tls-verification-disabled


def verified_urllib3_pool():
    return urllib3.PoolManager(cert_reqs=ssl.CERT_REQUIRED)  # ok: python-tls-verification-disabled


def verified_ssl_context():
    return ssl.create_default_context()  # ok: python-tls-verification-disabled


def urllib3_string_none_pool():
    return urllib3.PoolManager(cert_reqs="CERT_NONE")  # ruleid: python-tls-verification-disabled


def urllib3_numeric_none_pool():
    return urllib3.PoolManager(cert_reqs=0)  # ruleid: python-tls-verification-disabled


def urllib3_string_none_https_pool():
    return urllib3.HTTPSConnectionPool("example.test", cert_reqs="CERT_NONE")  # ruleid: python-tls-verification-disabled


def urllib3_numeric_none_https_pool():
    return urllib3.HTTPSConnectionPool("example.test", cert_reqs=0)  # ruleid: python-tls-verification-disabled


def imported_string_none_pool():
    return PoolManager(cert_reqs="CERT_NONE")  # ruleid: python-tls-verification-disabled


def imported_numeric_none_pool():
    return PoolManager(cert_reqs=0)  # ruleid: python-tls-verification-disabled


def imported_string_none_https_pool():
    return HTTPSConnectionPool("example.test", cert_reqs="CERT_NONE")  # ruleid: python-tls-verification-disabled


def imported_numeric_none_https_pool():
    return HTTPSConnectionPool("example.test", cert_reqs=0)  # ruleid: python-tls-verification-disabled


def verified_string_pool():
    return urllib3.PoolManager(cert_reqs="CERT_REQUIRED")  # ok: python-tls-verification-disabled


def verified_string_https_pool():
    return HTTPSConnectionPool("example.test", cert_reqs="CERT_REQUIRED")  # ok: python-tls-verification-disabled
