"""GET requests that can only reach public web sites (flows created by an external agent).

The flow author is not trusted here, and neither are the sites: both could point a request at the
machine's own services or at the cloud metadata server. So every hop (redirects included) must be
http(s) on the default port of a public DNS name, the name is resolved once, every address must be
global, and the connection is pinned to the address that was checked (no DNS rebinding).
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import time
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

import httpx

from dedalo.i18n import tr

MAX_BYTES = 3 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_URL = 1000

# The last label starts with a letter: no IP address in any notation (127.1, 0x7f.1, 2130706433...)
_HOST_RE = re.compile(r"(?=.{4,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]\Z")
_PRIVATE_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".corp", ".home.arpa", ".test", ".invalid")
_META_CHARSET_RE = re.compile(rb"<meta[^>]{0,200}charset=[\"']?([A-Za-z0-9_-]{2,40})", re.IGNORECASE)


class BlockedURL(ValueError):
    """The URL does not point to a public web site."""


def check_url(url: str) -> tuple[str, str, int, str]:
    """(scheme, host, port, path with query) of an acceptable URL. Does not resolve the name."""
    url = str(url or "").strip()
    if not url or len(url) > MAX_URL or "\\" in url or re.search(r"[\x00-\x20\x7f]", url):
        raise BlockedURL(tr("Invalid URL"))
    try:
        parts = urlsplit(url)
        port = parts.port
        host = (parts.hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
    except ValueError as exc:  # includes UnicodeError
        raise BlockedURL(tr("Invalid URL")) from exc
    if parts.scheme not in ("http", "https"):
        raise BlockedURL(tr("Only http and https URLs are allowed"))
    default = 443 if parts.scheme == "https" else 80
    if "@" in parts.netloc or port not in (None, default):
        raise BlockedURL(tr("The URL cannot carry credentials or a custom port"))
    if not _HOST_RE.match(host) or host.endswith(_PRIVATE_SUFFIXES):
        raise BlockedURL(tr("Not a public web address: {host}", host=host[:100]))
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._")
    if parts.query:
        path += "?" + quote(parts.query, safe="/%:@!$&'()*+,;=~-._?[]")
    return parts.scheme, host, default, path


def resolve_public(host: str, port: int) -> str:
    """One IPv4 address of the host, once all of them are known to be public."""
    try:
        found = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    except OSError as exc:
        raise ConnectionError(tr("Cannot resolve {host}", host=host)) from exc
    addresses = [str(f[4][0]) for f in found]
    for addr in addresses:
        ip = ipaddress.ip_address(addr)
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise BlockedURL(tr("Not a public web address: {host}", host=host[:100]))
    if not addresses:
        raise ConnectionError(tr("Cannot resolve {host}", host=host))
    return addresses[0]


class PublicResponse:
    """The part of a response that http_call uses."""

    def __init__(self, status_code: int, headers: Any, content: bytes):
        self.status_code = status_code
        self.headers = {str(k).lower(): str(v) for k, v in headers.items()}
        self.content = content

    @property
    def text(self) -> str:
        m = re.search(r"charset=[\"']?([\w-]+)", self.headers.get("content-type", ""), re.IGNORECASE)
        name = m.group(1) if m else ""
        if not name:
            meta = _META_CHARSET_RE.search(self.content[:4096])
            name = meta.group(1).decode("ascii") if meta else "utf-8"
        try:
            return self.content.decode(name, errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)


def _collect(chunks: Any, deadline: float) -> bytes:
    """Body of a response, limited in (decompressed) size and in time."""
    out = bytearray()
    for chunk in chunks:
        out += chunk
        if len(out) > MAX_BYTES:
            raise ConnectionError(tr("The response is larger than {mb} MB", mb=MAX_BYTES // (1024 * 1024)))
        if time.monotonic() > deadline:
            raise ConnectionError(tr("The site took too long to answer"))
    return bytes(out)


def _get_curl(scheme: str, host: str, port: int, path: str, ip: str, headers: dict[str, str], timeout: float, impersonate: str) -> PublicResponse:
    from curl_cffi import CurlOpt
    from curl_cffi import requests as curl

    options = {CurlOpt.RESOLVE: [f"{host}:{port}:{ip}"], CurlOpt.PROXY: "", CurlOpt.NOPROXY: "*"}
    with curl.Session(curl_options=options, trust_env=False) as session:
        kwargs: dict[str, Any] = {"impersonate": impersonate} if impersonate and impersonate != "none" else {}
        resp = session.get(f"{scheme}://{host}{path}", headers=headers, timeout=timeout, allow_redirects=False, stream=True, **kwargs)
        try:
            return PublicResponse(resp.status_code, resp.headers, _collect(resp.iter_content(), time.monotonic() + timeout))
        finally:
            resp.close()


def _get_httpx(scheme: str, host: str, port: int, path: str, ip: str, headers: dict[str, str], timeout: float) -> PublicResponse:
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        with client.stream(
            "GET", f"{scheme}://{ip}{path}", headers={**headers, "Host": host}, extensions={"sni_hostname": host},
        ) as resp:
            return PublicResponse(resp.status_code, resp.headers, _collect(resp.iter_bytes(), time.monotonic() + timeout))


def get(url: str, *, headers: dict[str, str] | None = None, timeout: float = 20.0, use_curl: bool = False, impersonate: str = "chrome") -> PublicResponse:
    """GET that only reaches public sites. Raises BlockedURL for anything else, at any hop."""
    for _ in range(MAX_REDIRECTS + 1):
        scheme, host, port, path = check_url(url)
        ip = resolve_public(host, port)
        if use_curl:
            resp = _get_curl(scheme, host, port, path, ip, dict(headers or {}), timeout, impersonate)
        else:
            resp = _get_httpx(scheme, host, port, path, ip, dict(headers or {}), timeout)
        location = resp.headers.get("location", "")
        if resp.status_code not in (301, 302, 303, 307, 308) or not location:
            return resp
        url = urljoin(f"{scheme}://{host}{path}", location)
    raise ConnectionError(tr("Too many redirects"))
