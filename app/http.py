"""Shared httpx client.

Why this exists: the sandbox egress proxy URL + its CA bundle come
from the environment (HTTPS_PROXY / SSL_CERT_FILE). httpx's default
trust_env parsing chokes on this proxy URL shape, and its default
certifi bundle does not contain the proxy's CA — so a plain
httpx.Client() fails here in two different ways. Configuring the
proxy + CA bundle explicitly fixes both. Without those env vars
(Oracle Cloud, a laptop) this is just a plain client.
"""
import os

import httpx


def client() -> httpx.Client:
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY")
    ca = (os.environ.get("SSL_CERT_FILE")
          or os.environ.get("REQUESTS_CA_BUNDLE")
          or os.environ.get("CURL_CA_BUNDLE"))
    kwargs: dict = {"timeout": 60.0, "trust_env": False}
    if proxy:
        kwargs["proxy"] = proxy
    if ca and os.path.exists(ca):
        kwargs["verify"] = ca
    return httpx.Client(**kwargs)
