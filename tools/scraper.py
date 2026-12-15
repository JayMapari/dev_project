"""Conservative webpage text extractor with SSRF and redirect safeguards."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


def _public_http_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        return False
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            addresses = [ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host, None)]
        except OSError:
            return False
    return all(address.is_global for address in addresses)


def extract_page_text(url: str, timeout: float = 8.0, max_bytes: int = 1_000_000) -> str:
    """Extract text from an accessible public page; never bypass access controls."""
    if not _public_http_url(url):
        raise ValueError("Only public HTTP(S) URLs are supported")
    try:
        import requests

        response = requests.get(
            url, timeout=timeout, allow_redirects=False,
            headers={"User-Agent": "ResearchAssistant/0.1 (polite fetcher)"}, stream=True,
        )
        try:
            if 300 <= response.status_code < 400:
                raise ValueError("Redirects are not followed by the scraper")
            response.raise_for_status()
            body = response.raw.read(max_bytes + 1, decode_content=True)
            if len(body) > max_bytes:
                body = body[:max_bytes]
            html = body.decode(response.encoding or "utf-8", errors="replace")
        finally:
            response.close()
        try:
            import trafilatura

            return trafilatura.extract(html) or ""
        except ImportError:
            from bs4 import BeautifulSoup

            return BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    except ValueError:
        raise
    except Exception as exc:
        raise RuntimeError(f"Could not extract page content: {exc}") from exc
