"""Direct, bounded public HTTP(S) access. This module never executes page content."""
from __future__ import annotations

import ipaddress
import re
import socket
from threading import Lock
from time import monotonic
from urllib.parse import unquote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import urllib3

MAX_BYTES = 1_000_000
BOT = "ResearchAssistant"
_REDIRECTS = {301, 302, 303, 307, 308}
_ORIGIN_LOCKS = [Lock() for _ in range(64)]
_POLICY_LOCK = Lock()


class FetchError(ValueError):
    """Only constant safe messages or HTTP status codes may reach session data."""


def remaining(deadline: float) -> float:
    left = deadline - monotonic()
    if left <= 0:
        raise FetchError("Page timeout")
    return left


def _public(address) -> bool:
    if not address.is_global or address.is_multicast or address.is_reserved or address.is_loopback:
        return False
    if address.version == 6:
        # Exclude translation, mapped, tunnel and special-use destinations.
        return (address in ipaddress.ip_network("2000::/3") and not address.sixtofour
                and not address.teredo and not address.is_site_local)
    # The Azure platform virtual address is routable inside hosted networks.
    return str(address) != "168.63.129.16"


def validate_url(url: str):
    if not isinstance(url, str) or len(url) > 4096 or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise FetchError("Invalid URL")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        raise FetchError("Invalid URL") from None
    if (parts.scheme not in ("http", "https") or parts.username is not None or
            port not in (None, 443 if parts.scheme == "https" else 80) or
            not host or "%" in host or not host.isascii()):
        raise FetchError("Blocked URL scheme, host or port")
    path = unquote(parts.path)
    if path.startswith("//") or "\\" in path or any(p in (".", "..") for p in path.split("/")):
        raise FetchError("Ambiguous request path")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if (not re.fullmatch(r"[a-z0-9.-]+", host) or "." not in host or ".." in host or
                host.endswith((".", ".localhost", ".local", ".internal", ".home.arpa", ".onion"))):
            raise FetchError("Blocked hostname")
    else:
        if not _public(address):
            raise FetchError("Non-public address")
    return parts._replace(fragment="")


def _resolve(host: str, port: int) -> str:
    try:
        addresses = [ipaddress.ip_address(entry[4][0]) for entry in
                     socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    except (OSError, ValueError, UnicodeError):
        raise FetchError("DNS lookup failed") from None
    if not addresses or not all(_public(address) for address in addresses):
        raise FetchError("Non-public DNS response")
    return str(addresses[0])


def _get(parts, deadline: float, limit: int, *, robots=False):
    port = 443 if parts.scheme == "https" else 80
    remaining(deadline)
    ip = _resolve(parts.hostname, port)
    # Pin the validated IP. Keep the original HTTP Host, SNI and certificate name.
    if parts.scheme == "https":
        pool = urllib3.HTTPSConnectionPool(ip, port, server_hostname=parts.hostname,
                                           assert_hostname=parts.hostname, cert_reqs="CERT_REQUIRED")
    else:
        pool = urllib3.HTTPConnectionPool(ip, port)
    headers = {"Host": parts.netloc, "User-Agent": BOT + "/1.0", "Accept-Encoding": "identity",
               "Accept": "text/plain" if robots else "text/html, application/xhtml+xml"}
    path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    with pool:
        response = pool.urlopen("GET", path, headers=headers, redirect=False, retries=False,
                                timeout=urllib3.Timeout(total=remaining(deadline)),
                                preload_content=False, decode_content=False)
        try:
            headers = response.headers
            if response.status != 200:
                return response.status, headers, b""
            mime = headers.get("Content-Type", "").split(";")[0].strip().lower()
            allowed = {"text/plain"} if robots else {"text/html", "application/xhtml+xml"}
            if mime not in allowed or headers.get("Content-Encoding", "identity").lower() != "identity":
                raise FetchError("Unsupported content type or encoding")
            size = headers.get("Content-Length")
            if size and (not size.isdecimal() or len(size) > 10 or int(size) > limit):
                raise FetchError("Response too large or invalid size")
            data = bytearray()
            while True:
                remaining(deadline)
                chunk = response.read1(min(65536, limit + 1 - len(data)), decode_content=False)
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > limit:
                    raise FetchError("Response too large")
            return response.status, headers, bytes(data)
        finally:
            response.close()


# A small per-origin policy cache. Lock stripes avoid repeat robots requests on fan-out.
_policies = {}


def _allowed(parts, deadline):
    origin = parts.scheme, parts.netloc.lower()
    lock = _ORIGIN_LOCKS[hash(origin) % len(_ORIGIN_LOCKS)]
    if not lock.acquire(timeout=remaining(deadline)):
        raise FetchError("Robots check timeout")
    try:
        with _POLICY_LOCK:
            expires, rules = _policies.get(origin, (0, None))
        if expires <= monotonic():
            target = parts._replace(path="/robots.txt", query="")
            status, headers, data = _get(target, deadline, 128_000, robots=True)
            if status not in (200, 404, 410):
                raise FetchError("Robots policy unavailable")
            rules = RobotFileParser()
            lines = data.decode("utf-8-sig", errors="replace").splitlines()
            # robotparser lacks glob matching on older Python. Broaden denies conservatively.
            for i, line in enumerate(lines):
                if line.lstrip().lower().startswith("disallow:"):
                    path = line.split(":", 1)[1].strip().split("#")[0]
                    if "*" in path or "$" in path:
                        lines[i] = "Disallow: " + (path.split("*")[0].rstrip("$") or "/")
            rules.parse(lines)
            if not re.search(r"no-store|no-cache|private|max-age\s*=\s*0", headers.get("Cache-Control", ""), re.I):
                with _POLICY_LOCK:
                    if len(_policies) >= 128:
                        _policies.pop(next(iter(_policies)), None)
                    _policies[origin] = (monotonic() + 300, rules)
        if (not rules.can_fetch(BOT, parts.geturl()) or rules.crawl_delay(BOT)
                or rules.request_rate(BOT)):
            raise FetchError("Robots policy restricts access")
    finally:
        lock.release()


def fetch_html(url: str, deadline: float, max_bytes: int = MAX_BYTES) -> tuple[bytes, str, bool]:
    """Return bounded HTML, final URL and whether the parsed result can be cached."""
    try:
        parts = validate_url(url)
        cacheable = True
        for _ in range(4):
            _allowed(parts, deadline)
            status, headers, data = _get(parts, deadline, min(max_bytes, MAX_BYTES))
            cacheable &= not re.search(r"no-store|private|no-cache|max-age=0", headers.get("Cache-Control", ""), re.I)
            if status in _REDIRECTS:
                location = headers.get("Location")
                if not location:
                    raise FetchError("Invalid redirect")
                target = validate_url(urljoin(parts.geturl(), location))
                if parts.scheme == "https" and target.scheme != "https":
                    raise FetchError("Insecure redirect")
                parts = target
                continue
            if status != 200:
                raise FetchError(f"HTTP {status}")
            if re.search(r"\b(none|noindex|nosnippet|noai)\b", headers.get("X-Robots-Tag", ""), re.I):
                raise FetchError("Page restricts reuse")
            return data, parts.geturl(), cacheable
        raise FetchError("Too many redirects")
    except FetchError:
        raise
    except (TimeoutError, urllib3.exceptions.TimeoutError):
        raise FetchError("Page timeout") from None
    except Exception:
        raise FetchError("Web request failed") from None


def extract_page_text(url: str, timeout: float = 8.0, max_bytes: int = MAX_BYTES) -> str:
    """Keep the original text-only entry point for callers outside the workflow."""
    from tools.content_extraction import extract_html

    html, final, _ = fetch_html(url, monotonic() + timeout, max_bytes)
    return extract_html(html, final)["content"]
