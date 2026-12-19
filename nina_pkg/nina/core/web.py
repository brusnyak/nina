"""Built-in web access, stdlib only: web_search (DuckDuckGo Lite, Wikipedia fallback) and web_fetch (guarded).

No external binary or API key is needed, so a bare VM has the same reach as a laptop."""
from __future__ import annotations

import html
import http.client
import ipaddress
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any

from .types import Tool, ToolCtx

UA = "Mozilla/5.0 (compatible; NinaAgent/1.0)"
MAX_BYTES = 400_000
MAX_REDIRECTS = 4
TOTAL_SECONDS = 20.0
TEXT_TYPES = ("text/", "application/json", "application/xml", "application/xhtml")


def _allow_private() -> bool:
    return os.environ.get("NINA_WEB_ALLOW_PRIVATE") == "1"


def check_url(url: str) -> str | None:
    """Return a refusal reason, or None when the URL may be fetched."""
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return "invalid URL"
    if p.scheme not in ("http", "https") or not p.hostname:
        return "only http and https URLs are allowed"
    if _allow_private():
        return None
    host = p.hostname
    try:
        infos = _resolve(host, p.port or (443 if p.scheme == "https" else 80))
    except OSError as err:
        return f"cannot resolve host: {err}"
    for info in infos:
        if _addr_refusal(info[4][0]):
            return f"blocked: {host} resolves to a non-public address"
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a: Any, **k: Any) -> None:  # we follow redirects ourselves so each hop is checked
        return None


def _addr_refusal(ip_text: str) -> str | None:
    ip = ipaddress.ip_address(ip_text.split("%")[0])
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
        return f"blocked: {ip_text} is a non-public address"
    return None


_tl = threading.local()
DNS_SECONDS = 5.0
_dns_slots = threading.BoundedSemaphore(8)  # a stuck resolver cannot pile up threads: at most 8 lookups outstanding


def _resolve(host: str, port: int) -> list[Any]:
    """getaddrinfo cannot be interrupted, so run it on a daemon thread and stop waiting after DNS_SECONDS."""
    box: dict[str, Any] = {}
    if not _dns_slots.acquire(blocking=False):
        raise OSError("too many DNS lookups are stuck; try again later")

    def work() -> None:
        try:
            box["r"] = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as err:
            box["e"] = err
        finally:
            _dns_slots.release()  # held until the lookup really finishes, not until we stop waiting

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(DNS_SECONDS)
    if t.is_alive():
        raise OSError(f"DNS lookup for {host} timed out after {DNS_SECONDS:g}s")
    if "e" in box:
        raise box["e"]
    return box["r"]


def _connect_checked(host: str, port: int, timeout: float) -> socket.socket:
    """Resolve once, validate the addresses actually used, and connect to one of them (defeats DNS rebinding)."""
    last: Exception = OSError(f"cannot resolve {host}")
    for fam, kind, proto, _, sa in _resolve(host, port):
        if not _allow_private():
            why = _addr_refusal(sa[0])
            if why:
                raise OSError(why)
        try:
            sock = socket.socket(fam, kind, proto)
            sock.settimeout(timeout)
            sock.connect(sa)
            getattr(_tl, "socks", []).append(sock)
            return sock
        except OSError as err:
            last = err
    raise last


class _PinnedHTTP(http.client.HTTPConnection):
    def connect(self) -> None:
        self.sock = _connect_checked(self.host, self.port, self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self) -> None:
        sock = _connect_checked(self.host, self.port, self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)  # type: ignore[attr-defined]
        # TLS wrapping detaches the raw socket; the deadline must shut down the live socket.
        getattr(_tl, "socks", []).append(self.sock)


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_PinnedHTTP, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_PinnedHTTPS, req, context=self._context)


def _get(url: str, timeout: float = 10.0, want_type: bool = False) -> Any:
    """GET with no proxy, no auto-redirect, connect-time address validation, a byte cap and a total deadline."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json;q=0.9,*/*;q=0.5"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect, _HTTPHandler, _HTTPSHandler)
    deadline = time.monotonic() + TOTAL_SECONDS
    truncated = False
    socks: list[socket.socket] = []
    _tl.socks = socks

    def _kill() -> None:  # a trickling server cannot hold the tool past the deadline
        for sk in socks:
            try:
                sk.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    timer = threading.Timer(TOTAL_SECONDS, _kill)
    timer.daemon = True
    timer.start()
    try:
        with opener.open(req, timeout=timeout) as resp:
            return _read_body(resp, deadline, want_type)
    finally:
        timer.cancel()
        _tl.socks = []


def _read_body(resp: Any, deadline: float, want_type: bool) -> Any:
    truncated = False
    chunks, size = [], 0
    while size <= MAX_BYTES:
        if time.monotonic() > deadline:
            truncated = True
            break
        try:
            chunk = resp.read(16384)
        except OSError:
            truncated = True  # connection killed by the deadline: keep what arrived
            break
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    body = b"".join(chunks)
    if len(body) > MAX_BYTES:
        body, truncated = body[:MAX_BYTES], True
    ctype = resp.headers.get("Content-Type", "")
    charset = resp.headers.get_content_charset() or "utf-8"
    text = body.decode(charset, errors="replace")
    return (text, ctype, truncated) if want_type else text


class _TextParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "template"}
    BREAK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "pre", "table"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data)


def html_to_text(src: str) -> str:
    p = _TextParser()
    p.feed(src)
    text = "".join(p.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


_LINK = re.compile(r"""<a\b[^>]*?href=["']([^"']+)["'][^>]*?class=['"]result-link['"][^>]*>(.*?)</a>""", re.S | re.I)
_SNIP = re.compile(r"""<td[^>]*class=['"]result-snippet['"][^>]*>(.*?)</td>""", re.S | re.I)


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def _real_url(href: str) -> str:
    href = html.unescape(href)
    if href.startswith("//"):
        href = "https:" + href
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)
    return q["uddg"][0] if "uddg" in q else href


def parse_ddg(page: str) -> list[dict[str, str]]:
    links, snips = _LINK.findall(page), _SNIP.findall(page)
    out = []
    for i, (href, title) in enumerate(links):
        out.append({"title": _clean(title), "url": _real_url(href), "snippet": _clean(snips[i]) if i < len(snips) else "",
                    "source": "duckduckgo"})
    return out


def web_search(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    q = str(a.get("query") or "").strip()
    if not q:
        return {"ok": False, "error": "query is required"}
    n = max(1, min(10, int(a.get("max_results") or 5)))
    errors: list[str] = []
    try:
        res = parse_ddg(_get("https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": q}), timeout=10))
        if res:
            return {"ok": True, "query": q, "results": res[:n]}
        errors.append("duckduckgo returned no results")
    except (OSError, urllib.error.URLError) as err:
        errors.append(f"duckduckgo: {err}")
    try:
        qs = urllib.parse.urlencode({"action": "query", "list": "search", "srsearch": q, "srlimit": str(n), "format": "json"})
        data = json.loads(_get("https://en.wikipedia.org/w/api.php?" + qs))
        res = [{"title": it["title"], "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(it["title"].replace(" ", "_")),
                "snippet": _clean(it.get("snippet", "")), "source": "wikipedia"} for it in data.get("query", {}).get("search", [])]
        if res:
            return {"ok": True, "query": q, "results": res[:n], "note": "wikipedia fallback; general web search was unavailable"}
        errors.append("wikipedia returned no results")
    except (OSError, ValueError, KeyError, urllib.error.URLError) as err:
        errors.append(f"wikipedia: {err}")
    return {"ok": False, "error": "web search failed: " + "; ".join(errors)}


def web_fetch(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    url = str(a.get("url") or "").strip()
    limit = max(500, min(20000, int(a.get("max_chars") or 8000)))
    for _ in range(MAX_REDIRECTS + 1):
        why = check_url(url)
        if why:
            return {"ok": False, "error": why if why.startswith("blocked") else f"blocked: {why}"}
        try:
            text, ctype, cut = _get(url, want_type=True)
        except urllib.error.HTTPError as err:
            err.close()
            if err.code in (301, 302, 303, 307, 308) and err.headers.get("Location"):
                url = urllib.parse.urljoin(url, err.headers["Location"])
                continue
            return {"ok": False, "error": f"HTTP {err.code} for {url}"}
        except (OSError, urllib.error.URLError) as err:
            return {"ok": False, "error": f"fetch failed: {err}"}
        if not ctype.lower().startswith(TEXT_TYPES):
            return {"ok": False, "error": f"unsupported content type '{ctype}'; only text pages are read"}
        body = html_to_text(text) if "html" in ctype.lower() else text.strip()
        out: dict[str, Any] = {"ok": True, "url": url, "text": body[:limit]}
        if cut:
            out["truncated"] = True
            out["note"] = "the page was cut at the download cap or deadline; this is only its beginning"
        elif len(body) > limit:
            out["truncated"] = True
            out["note"] = f"{len(body)} chars total; pass a larger max_chars (max 20000) or fetch a more specific URL"
        return out
    return {"ok": False, "error": "blocked: too many redirects"}


def web_tools() -> list[Tool]:
    S, I = {"type": "string"}, {"type": "integer"}
    return [
        Tool("web_search", "Search the web (built in, no key). Use for anything outside the repo or that may have changed: facts, docs, news, prices, how other tools work. Returns title, url, snippet. Follow up with web_fetch on the best 1-3 results and cite their URLs.",
             {"type": "object", "properties": {"query": S, "max_results": I}, "required": ["query"]}, web_search, "read", ("web", "internet", "research")),
        Tool("web_fetch", "Fetch one http/https page and return its readable text (max 20000 chars).",
             {"type": "object", "properties": {"url": S, "max_chars": I}, "required": ["url"]}, web_fetch, "read", ("web", "internet", "page")),
    ]
