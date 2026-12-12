"""Owner-side enrichment. Pending work and the last good result live in SQLite."""
import http.client
import ipaddress
import json
import logging
import re
import socket
import sqlite3
import subprocess
import sys
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from library import WATCH_PREFIX, normalize

DAY = 86400


class Unavailable(Exception):
    """The source explicitly reports removal or restricted availability."""


def video_metadata(video_id):
    result = subprocess.run([
        sys.executable, "-I", "-m", "yt_dlp", "--ignore-config", "--no-plugin-dirs",
        "--no-playlist", "--skip-download", "--dump-single-json", "--socket-timeout", "8",
        "--retries", "1", "--extractor-retries", "1", "--", WATCH_PREFIX + video_id,
    ], capture_output=True, timeout=40, encoding="utf-8", errors="replace")
    if result.returncode:
        if re.search(r"video unavailable|private video|video has been removed|video has been deleted",
                     result.stderr, re.I):
            raise Unavailable
        raise ValueError("YouTube lookup failed")
    info = json.loads(result.stdout)
    if info.get("id") != video_id or not info.get("title"):
        raise ValueError("Missing or mismatched video")
    date = info.get("upload_date") or info.get("release_date")
    if date and re.fullmatch(r"\d{8}", date):
        date = f"{date[:4]}-{date[4:6]}-{date[6:]}"
    return {
        "title": info["title"][:500],
        "description": (info.get("description") or "")[:5000],
        "channel": info.get("channel") or info.get("uploader"),
        "channel_id": info.get("channel_id"),
        "published": date,
        "duration_seconds": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "categories": info.get("categories") or [],
        "tags": (info.get("tags") or [])[:80],
        "language": info.get("language"),
        "view_count": info.get("view_count"),
        "availability": info.get("availability") or "available",
    }


class PageHead(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = {}
        self.title = ""
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title":
            self.in_title = True
        if tag == "meta":
            name = attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or ""
            value = (attrs.get("content") or "").strip()
            if value:
                self.values.setdefault(name.lower(), value[:2000])
        if tag == "time" and attrs.get("datetime"):
            self.values.setdefault("datetime", attrs["datetime"][:100])

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data

    def fields(self):
        def first(*keys):
            return next((self.values[k] for k in keys if k in self.values), None)

        return {
            "title": (first("og:title", "twitter:title") or self.title.strip())[:500],
            "description": first("description", "og:description", "twitter:description"),
            "author": first("author", "article:author", "byl"),
            "published": first("article:published_time", "datepublished", "date", "datetime"),
        }


def public_connection(parts):
    if parts.port is not None and parts.port != (443 if parts.scheme == "https" else 80):
        raise ValueError("Nonstandard web port")
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = cls(parts.hostname, timeout=8)
    # Pin the validated address while retaining the hostname for Host and TLS.
    addresses = socket.getaddrinfo(parts.hostname, connection.port, type=socket.SOCK_STREAM)
    for _, _, _, _, address in addresses:
        ip = ipaddress.ip_address(address[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValueError("Only public web addresses can be fetched")
    family, socktype, proto, _, address = addresses[0]

    def connect(_endpoint, timeout, source_address):
        sock = socket.socket(family, socktype, proto)
        try:
            sock.settimeout(timeout)
            sock.connect(address)
            return sock
        except OSError:
            sock.close()
            raise

    connection._create_connection = connect
    return connection


def page_metadata(url):
    for _ in range(4):
        url, kind = normalize(url)
        if kind != "page":
            raise ValueError("Expected an article")
        parts = urlsplit(url)
        conn = public_connection(parts)
        try:
            target = parts.path or "/"
            if parts.query:
                target += "?" + parts.query
            conn.request("GET", target, headers={"User-Agent": "yt-recs/1", "Accept": "text/html"})
            with conn.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308) and response.getheader("Location"):
                    url = urljoin(url, response.getheader("Location"))
                    continue
                if response.status in (404, 410):
                    raise Unavailable
                if response.status != 200 or response.headers.get_content_type() not in (
                    "text/html", "application/xhtml+xml"
                ):
                    raise ValueError("Expected HTML")
                parser = PageHead()
                charset = response.headers.get_content_charset() or "utf-8"
                parser.feed(response.read(512 * 1024).decode(charset, errors="replace"))
                fields = parser.fields()
                if not any(fields.values()):
                    raise ValueError("No article fields")
                return fields
        finally:
            conn.close()
    raise ValueError("Too many redirects")


def fetch(item):
    if item["youtube_id"]:
        return video_metadata(item["youtube_id"])
    # Bound total runtime, including DNS, redirects and slow response bodies.
    result = subprocess.run([sys.executable, __file__], input=item["url"], text=True,
                            capture_output=True, timeout=25)
    if result.returncode == 2:
        raise Unavailable
    result.check_returncode()
    return json.loads(result.stdout)


def process_one(library):
    now = int(time.time())
    with library.connect() as db:
        item = db.execute("""SELECT id,youtube_id,url FROM items WHERE next_refresh<=?
                           ORDER BY next_refresh,id LIMIT 1""", (now,)).fetchone()
    if item is None:
        return False

    # Never hold a transaction open during network I/O.
    payload = None
    try:
        payload = json.dumps(fetch(item), allow_nan=False)
        status, delay = "ready", 7 * DAY
    except Unavailable:
        status, delay = "unavailable", 7 * DAY
    except Exception as exc:
        logging.warning("Metadata for item %d failed (%s)", item["id"], type(exc).__name__)
        status, delay = "failed", DAY
    finished = int(time.time())
    with library.connect() as db:
        db.execute("""UPDATE items SET metadata=coalesce(?,metadata),
                      refreshed_at=coalesce(?,refreshed_at), metadata_status=?,
                      last_attempt=?, next_refresh=? WHERE id=?""",
                   (payload, finished if payload else None, status, finished,
                    finished + delay, item["id"]))
    return True


def worker(library, stop):
    while not stop.is_set():
        try:
            worked = process_one(library)
        except sqlite3.Error:
            logging.exception("Metadata queue unavailable")
            worked = False
        stop.wait(1 if worked else 3)


if __name__ == "__main__":
    try:
        print(json.dumps(page_metadata(sys.stdin.read())))
    except Unavailable:
        sys.exit(2)
