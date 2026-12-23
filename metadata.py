"""Owner-side enrichment. Pending work and the last good result live in SQLite."""

import codecs
import http.client
import ipaddress
import json
import logging
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from catalog import AUTOMATIC_METADATA, source_name
from library import WATCH_PREFIX, normalize

DAY = 86400
RATE_LIMITED = "Rate limited · wait before retrying."
FIRST_PAUSE = 3600


def pauses(db):
    """Derive pauses from saved failures, so they survive restarts without another table."""
    return dict(
        db.execute(
            """SELECT source_name(youtube_id,url),max(next_refresh) FROM items
            WHERE metadata_status='failed' AND failure=? AND next_refresh>unixepoch()
            GROUP BY 1 ORDER BY 1""",
            (RATE_LIMITED,),
        ).fetchall()
    )


def pause_length(db, item):
    """Double the previous pause until the source answers a lookup again."""
    source = source_name(item["youtube_id"], item["url"])
    row = db.execute(
        """SELECT metadata_status,failure,next_refresh-last_attempt FROM items
        WHERE last_attempt IS NOT NULL AND metadata_status IN ('ready','unavailable','failed')
        AND source_name(youtube_id,url)=?
        AND (metadata_status!='failed' OR failure=?)
        ORDER BY last_attempt DESC,metadata_status!='failed' DESC LIMIT 1""",
        (source, RATE_LIMITED),
    ).fetchone()
    if row and row[0] == "failed" and row[2] > 0:
        return min(row[2] * 2, DAY)
    return FIRST_PAUSE


class Unavailable(Exception):
    """The source explicitly reports removal or restricted availability."""


def run_bounded(command, *, timeout, input=None):
    """Keep child runtimes in one process group and reap the direct child."""
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=os.name == "posix",
        encoding="utf-8",
        errors="replace",
    ) as child:
        try:
            out, err = child.communicate(input, timeout=timeout)
        except BaseException:
            try:
                if os.name == "posix":
                    os.killpg(child.pid, signal.SIGKILL)
                else:
                    child.kill()
            except ProcessLookupError:
                pass
            child.communicate()
            raise
        return subprocess.CompletedProcess(command, child.returncode, out, err)


# YouTube asks suspected bots to sign in or solve a captcha, and names its session limit.
# Age and membership prompts are ordinary denials.
RATE_LIMIT = re.compile(
    r"\bhttp (?:error )?429\b|too many requests|not a bot"
    r"|rate-limited by youtube|requiring a captcha challenge",
    re.IGNORECASE,
)


def failure(exc):
    message = str(exc).lower()
    if isinstance(exc, Unavailable):
        return "Unavailable · the source reports a private, removed or missing item."
    if any(
        term in message
        for term in ("modulenotfounderror", "no module named", "javascript runtime", "js runtime")
    ):
        return "Dependency · run python manage.py doctor."
    if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) or "timed out" in message:
        return "Timeout · retry later."
    if "certificate" in message or "ssl" in message:
        return "TLS · check the certificate chain and system clock."
    if RATE_LIMIT.search(message):
        return RATE_LIMITED
    if "public web" in message or "nonstandard" in message:
        return "Unsupported address · use a public HTTP(S) site on its default port."
    if (
        "resolve" in message
        or "resolution" in message
        or "network" in message
        or "getaddrinfo" in message
    ):
        return "Network · check connectivity and DNS."
    if "403" in message or "sign in" in message:
        return "Access denied · the source may require sign-in."
    return "Extraction failed · check the source or correct the metadata manually."


def video_metadata(video_id):
    result = run_bounded(
        [
            sys.executable,
            "-I",
            "-m",
            "yt_dlp",
            "--ignore-config",
            "--no-plugin-dirs",
            "--js-runtimes",
            "node",
            "--no-playlist",
            "--skip-download",
            "--dump-single-json",
            "--socket-timeout",
            "8",
            "--retries",
            "1",
            "--extractor-retries",
            "1",
            "--",
            WATCH_PREFIX + video_id,
        ],
        timeout=40,
    )
    if result.returncode:
        # The session limit can start with "Video unavailable." for a working video.
        if not RATE_LIMIT.search(result.stderr) and re.search(
            r"video unavailable|private video|video has been removed|video has been deleted",
            result.stderr,
            re.IGNORECASE,
        ):
            raise Unavailable
        raise ValueError(result.stderr)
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
        "author": info.get("uploader"),
        "uploader_id": info.get("uploader_id"),
        "published": date,
        "duration_seconds": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "categories": info.get("categories") or [],
        "tags": (info.get("tags") or [])[:80],
        "language": info.get("language"),
        "view_count": info.get("view_count"),
        "like_count": info.get("like_count"),
        "comment_count": info.get("comment_count"),
        "channel_follower_count": info.get("channel_follower_count"),
        "availability": info.get("availability"),
        "license": info.get("license"),
        "live_status": info.get("live_status"),
    }


class PageHead(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = {}
        self.title = ""
        self.in_title = False
        self.svg = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "svg":
            self.svg += 1
        # Inline icons have titles too. Keep the first one that belongs to the document.
        if tag == "title" and not self.svg and not self.title.strip():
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
        if tag == "svg" and self.svg:
            self.svg -= 1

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

    def image(self, base):
        """Keep a web address only. The thumbnail service checks it again before use."""
        for key in ("og:image", "og:image:url", "og:image:secure_url", "twitter:image"):
            if key in self.values:
                try:
                    url, kind = normalize(urljoin(base, self.values[key]))
                except ValueError:
                    continue
                if kind == "page":
                    return url
        return None


class DeclaredCharset(HTMLParser):
    """Find the first charset declared in either meta form."""

    charset = None

    def handle_starttag(self, tag, attrs):
        if tag != "meta" or self.charset:
            return
        attrs = dict(attrs)
        self.charset = attrs.get("charset")
        if (attrs.get("http-equiv") or "").lower() == "content-type":
            match = re.search(r"charset\s*=\s*[\"']?([^\s\"';]+)", attrs.get("content") or "", re.I)
            self.charset = self.charset or (match and match[1])


def decode_page(body, charset):
    """Prefer the HTTP charset, then a byte order mark, then a declaration in the document."""
    if not charset:
        for mark, name in (
            (codecs.BOM_UTF8, "utf-8-sig"),
            (codecs.BOM_UTF16_LE, "utf-16"),
            (codecs.BOM_UTF16_BE, "utf-16"),
        ):
            if body.startswith(mark):
                charset = name
                break
        else:
            parser = DeclaredCharset()
            parser.feed(body[:4096].decode("latin-1"))
            charset = (parser.charset or "utf-8").strip()
            # A declaration that is readable as ASCII cannot be in a wider encoding.
            if charset.lower().startswith(("utf-16", "utf-32")):
                charset = "utf-8"
    try:
        return body.decode(charset, errors="replace")
    except (LookupError, ValueError):
        return body.decode("utf-8", errors="replace")


def check_port(parts):
    if parts.port is not None and parts.port != (443 if parts.scheme == "https" else 80):
        raise ValueError("Nonstandard web port")


def check_public(addresses):
    for _, _, _, _, address in addresses:
        ip = ipaddress.ip_address(address[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValueError("Only public web addresses can be fetched")


def public_connection(parts):
    check_port(parts)
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = cls(parts.hostname, timeout=8)
    # Pin the validated address while retaining the hostname for Host and TLS.
    addresses = socket.getaddrinfo(parts.hostname, connection.port, type=socket.SOCK_STREAM)
    check_public(addresses)

    def connect(_endpoint, timeout, source_address):
        last = OSError("No address available")
        for family, socktype, proto, _, address in addresses:
            sock = None
            try:
                sock = socket.socket(family, socktype, proto)
                sock.settimeout(timeout)
                sock.connect(address)
                return sock
            except OSError as exc:
                last = exc
                if sock is not None:
                    sock.close()
        raise last

    connection._create_connection = connect
    return connection


def page_metadata(url):
    for _ in range(4):
        url, kind = normalize(url)
        if kind != "page":
            raise ValueError("Expected an article")
        parts = urlsplit(url)
        # Use the catalog APIs instead of scraping pages, including on redirects.
        host = (parts.hostname or "").rstrip(".")
        if any(
            host == domain or host.endswith("." + domain)
            for domain in ("openlibrary.org", "musicbrainz.org", "coverartarchive.org")
        ):
            raise Unavailable
        conn = public_connection(parts)
        try:
            target = parts.path or "/"
            if parts.query:
                target += "?" + parts.query
            conn.request(
                "GET", target, headers={"User-Agent": "media-recs/1", "Accept": "text/html"}
            )
            with conn.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308) and response.getheader("Location"):
                    url = urljoin(url, response.getheader("Location"))
                    continue
                if response.status in (404, 410):
                    raise Unavailable
                if response.status == 429:
                    raise ValueError("HTTP 429")
                if response.status != 200 or response.headers.get_content_type() not in (
                    "text/html",
                    "application/xhtml+xml",
                ):
                    raise ValueError("Expected HTML")
                parser = PageHead()
                parser.feed(
                    decode_page(response.read(512 * 1024), response.headers.get_content_charset())
                )
                fields = parser.fields()
                if not any(fields.values()):
                    raise ValueError("No article fields")
                return fields | {"thumbnail": parser.image(url)}
        finally:
            conn.close()
    raise ValueError("Too many redirects")


def fetch(item):
    if item["youtube_id"]:
        return video_metadata(item["youtube_id"])
    # Bound total runtime, including DNS, redirects and slow response bodies.
    result = run_bounded([sys.executable, __file__], input=item["url"], timeout=25)
    if result.returncode == 2:
        raise Unavailable
    if result.returncode:
        raise ValueError(result.stderr)
    return json.loads(result.stdout)


def process_one(library, stop=None):
    with library.transaction() as db:
        settings = db.execute("SELECT * FROM settings").fetchone()
        # A crashed worker loses its claim after the bounded fetch window.
        db.execute(
            "UPDATE runtime SET active=NULL,epoch=epoch+1 WHERE active IS NOT NULL AND claim_until<=unixepoch()"
        )
        if db.execute("SELECT active FROM runtime").fetchone()[0] is not None:
            return False
        item = db.execute(
            f"""SELECT id,youtube_id,url,revision FROM items
            WHERE kind!='work' AND next_refresh<=unixepoch()
            AND (next_refresh=-1 OR (? AND {AUTOMATIC_METADATA}))
            AND source_name(youtube_id,url) NOT IN (SELECT value FROM json_each(?))
            ORDER BY next_refresh,id LIMIT 1""",
            (settings["automatic"], json.dumps(list(pauses(db)))),
        ).fetchone()
        if item is None:
            return False
        epoch = db.execute(
            """UPDATE runtime SET active=?,claim_until=unixepoch()+90,
            epoch=epoch+1 RETURNING epoch""",
            (item["id"],),
        ).fetchone()[0]
    payload = error = None
    status = "ready"
    try:
        payload = json.dumps(fetch(item), allow_nan=False)
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        http.client.HTTPException,
        Unavailable,
    ) as exc:
        error = failure(exc)
        status = "unavailable" if isinstance(exc, Unavailable) else "failed"
    finished = int(time.time())
    # Retry only persistence. Never repeat the external call on contention.
    for attempt in range(3):
        try:
            complete(library, item, epoch, finished, status, payload, error)
            return True
        except sqlite3.OperationalError as exc:
            if attempt == 2 or getattr(exc, "sqlite_errorcode", None) not in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                raise
            if stop is not None and stop.wait(0.25):
                return False


def complete(library, item, epoch, finished, status, payload, error):
    with library.transaction() as db:
        settings = db.execute("SELECT * FROM settings").fetchone()
        limited = error == RATE_LIMITED
        if limited:
            delay = pause_length(db, item)
        else:
            delay = settings["retry_hours"] * 3600 if status == "failed" else settings["days"] * DAY
        db.execute(
            f"""UPDATE items SET metadata=coalesce(?,metadata),
                  refreshed_at=coalesce(?,refreshed_at),metadata_status=?,failure=?,
                  last_attempt=?,next_refresh=CASE WHEN ? OR {AUTOMATIC_METADATA} THEN ? ELSE 0 END
                  WHERE id=? AND revision=?
                  AND (SELECT epoch FROM runtime)=?""",
            (
                payload,
                finished if payload else None,
                status,
                error,
                finished,
                limited,
                finished + delay,
                item["id"],
                item["revision"],
                epoch,
            ),
        )
        db.execute("UPDATE runtime SET active=NULL WHERE epoch=?", (epoch,))


def worker(library, stop):
    while not stop.is_set():
        try:
            worked = process_one(library, stop)
        except sqlite3.Error:
            logging.getLogger(__name__).exception("Metadata queue unavailable")
            worked = False
        stop.wait(1 if worked else 3)


if __name__ == "__main__":
    try:
        print(json.dumps(page_metadata(sys.stdin.read())))
    except Unavailable:
        sys.exit(2)
