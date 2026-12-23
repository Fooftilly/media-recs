"""One local library. All writes use short SQLite transactions."""

import json
import os
import re
import sqlite3
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    TypeAdapter,
    ValidationError,
    model_validator,
)

import access
import catalog
import discovery
import media
import organizer
import semantics
import work_identity as works
from launch_guard import trusted_directory

HTTP = TypeAdapter(HttpUrl)


class Group(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=80)


class Recommendation(media.MediaFields):
    @property
    def work_creator(self):
        return self.creator

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    url: str = Field(max_length=2083)
    title: str = Field(min_length=1, max_length=250)
    channel: str | None = Field(default=None, min_length=1, max_length=200)
    channel_id: str | None = Field(default=None, min_length=1, max_length=120)
    inspired_by: list[int] = Field(default_factory=list, max_length=5)
    preferences_used: list[str] = Field(default_factory=list, max_length=8)
    topics: list[str] = Field(default_factory=list, max_length=25)
    reason: str = Field(min_length=1, max_length=600)


IMDB_TITLE = re.compile(r"https?://(?:(?:www|m)\.)?imdb\.com\.?/title/(tt[0-9]{7,12})/?(?:[?#].*)?")


def imdb_title(url):
    match = IMDB_TITLE.fullmatch(url or "")
    return match[1] if match else None


def bind_imdb(screen: media.ScreenMatch | None, url: str | None):
    """Direct IMDb title links and provider matches must describe the same title."""
    if screen and (title_id := imdb_title(url)):
        if screen.imdb_id and screen.imdb_id != title_id:
            raise ValueError("The IMDb URL and metadata identify different titles.")
        screen.imdb_id = title_id


class MediaRecommendation(Recommendation, media.MatchedMedia):
    media_type: media.MediaType
    screen: media.ScreenMatch | None = Field(
        default=None,
        description="Verified film or series data. Use TVmaze for shows, Wikidata for films or TMDB with tmdb_type movie/tv. Supply the provider ID as a string and the IMDb tt ID when known.",
    )

    @model_validator(mode="after")
    def match_link(self):
        if self.screen:
            bind_imdb(self.screen, str(parse_http_url(self.url)))
        return self

    @property
    def work_creator(self):
        if not self.creator and self.identity.music:
            return self.identity.music.artists[0].name
        record = self.identity.paper or self.identity.book
        if not self.creator and record and record.authors:
            return record.authors[0]
        if self.creator or not self.screen:
            return self.creator
        return self.screen.created_by if self.screen.is_tv else self.screen.director


def parse_http_url(raw: str) -> HttpUrl:
    raw = raw.strip()
    if not re.match(r"^https?://", raw, re.IGNORECASE) or re.search(r"[\s\\\x00-\x1f]", raw):
        raise ValueError("Use a full http:// or https:// URL without spaces.")
    try:
        parsed = HTTP.validate_python(raw)
    except ValidationError:
        raise ValueError("Invalid web address.") from None
    if parsed.username or parsed.password:
        raise ValueError("Remove login information from the URL.")
    return parsed


def normalize(raw: str) -> tuple[str, str]:
    raw = raw.strip()
    parsed = parse_http_url(raw)
    host = parsed.host.rstrip(".")
    short = host in {"youtu.be", "www.youtu.be"}
    if not short and host not in {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "www.youtube-nocookie.com",
        "youtube-nocookie.com",
    }:
        page = str(parsed)
        if len(page) > 2083:
            raise ValueError("The encoded URL exceeds 2,083 characters. Use a shorter link.")
        return page, "page"
    # Check the original path before URL normalization can collapse segments.
    parts = urlsplit(raw)
    if not parts.netloc or parsed.port != (443 if parsed.scheme == "https" else 80):
        raise ValueError("Use the standard YouTube port.")
    path = parts.path.removesuffix("/")
    if short:
        video = path.removeprefix("/")
    elif path == "/watch":
        ids = parse_qs(parts.query, keep_blank_values=True).get("v", [])
        video = ids[0] if len(ids) == 1 else ""
    elif match := re.fullmatch(r"/(?:shorts|embed|live|v)/([^/]+)", path):
        video = match[1]
    else:
        raise ValueError("Use a direct YouTube video link.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        raise ValueError("Invalid YouTube video ID.")
    return video, "video"


WATCH_PREFIX = "https://www.youtube.com/watch?v="


def can_block_site(host):
    """Only offer shortcuts for hosts that can round-trip through a site rule."""
    if not host:
        return False
    if host.startswith("["):
        return True
    labels = host.split(".")
    return (
        len(host) <= 253
        and len(labels) >= 2
        and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
    )


def site_rule(value):
    raw = value if "://" in value else "https://" + value
    if not re.match(r"^https?://[^/?#]", raw, re.I):
        raise ValueError("Enter a domain or an HTTP or HTTPS link.")
    parsed = parse_http_url(raw)
    host = catalog.source_site(None, str(parsed))
    if not can_block_site(host):
        raise ValueError("Enter a full domain such as example.org.")
    return host


def upsert_rule(db, rule: catalog.Rule):
    value = rule.value
    if rule.kind != "channel" and rule.preference != "exclude":
        raise ValueError("Only channels support prefer and avoid.")
    if rule.kind == "site":
        value = site_rule(value)
    elif len(value) > (200 if rule.kind == "channel" else 160):
        raise ValueError("Rule value is too long.")
    if rule.kind == "video" and not re.fullmatch(r"[a-zA-Z0-9_-]{11}", value):
        value, kind = normalize(value)
        if kind != "video":
            raise ValueError("Enter a video link or ID.")
    if rule.kind == "topic":
        value = catalog.normalize_phrase(value)
    db.execute(
        """INSERT INTO rules(kind,rule_key,value,preference) VALUES(?,?,?,?)
           ON CONFLICT(kind,rule_key) DO UPDATE SET
           value=excluded.value, preference=excluded.preference""",
        (rule.kind, catalog.rule_key(rule.kind, value), value, rule.preference),
    )


def link(key, kind):
    if kind == "work":
        return None
    return WATCH_PREFIX + key if kind == "video" else key


def tag_name(value):
    name = catalog.normalize_phrase(value)
    if not 1 <= len(name) <= 60 or "," in name or "\x00" in name:
        raise ValueError("Each tag needs 1–60 characters without commas.")
    return name


def group_name(db, group_id):
    if group_id is None:
        return ""
    group = db.execute("SELECT name FROM topics WHERE id=?", (group_id,)).fetchone()
    if not group:
        raise ValueError("Unknown group.")
    return group[0]


IDENTITY_COLUMN = {"video": "youtube_id", "page": "url", "work": "work_key"}


def existing_item_id(db, kind, key, screen):
    """A duplicate key must not silently discard a different selected match."""
    column = IDENTITY_COLUMN[kind]
    item = db.execute(f"SELECT id,screen FROM items WHERE {column}=?", (key,)).fetchone()
    return check_screen_duplicate(item, screen)


def check_screen_duplicate(item, screen):
    if screen:
        saved = json.loads(item["screen"]) or {}
        if (
            saved.get("provider"),
            saved.get("tmdb_type"),
            saved.get("source_id"),
        ) != screen.identity:
            raise ValueError(
                "This entry is already saved without this match. Review the saved item in Edit details."
            )
        for field in ("imdb_id", "wikidata_id"):
            incoming = getattr(screen, field)
            if saved.get(field) and incoming and saved[field] != incoming:
                raise ValueError("External title IDs conflict with the saved match.")
    return item["id"]


def claimed_item(db, kind, key, work, screen):
    """Check the original and alternate identities together before owner writes."""
    hit = works.find(db, works.urls(work, key if kind == "page" else None))
    if not hit:
        return None
    column = IDENTITY_COLUMN[kind]
    if kind != "page":
        matched = db.execute(f"SELECT id FROM items WHERE {column}=?", (key,)).fetchone()
        if kind == "video" and not matched:
            raise ValueError("A different item already uses this video's alternate link.")
        if matched and matched[0] != hit[0]:
            raise ValueError("The links belong to different saved items.")
    works.validate_duplicate(db, hit[0], work)
    saved = db.execute("SELECT id,screen FROM items WHERE id=?", (hit[0],)).fetchone()
    check_screen_duplicate(saved, screen)
    return saved


def screen_claims(screen: media.ScreenMatch | None, url: str | None):
    """Use one key for a Wikidata title whether primary or linked from TMDB."""
    claims = {}
    if screen and screen.provider != "Wikidata":
        claims["provider"] = screen.identity
    if screen and screen.wikidata_key:
        claims["wikidata"] = screen.wikidata_key
    if imdb := (screen.imdb_id if screen else None) or imdb_title(url):
        claims["imdb"] = imdb
    return claims


def screen_predicates(claims):
    """Match the same screen IDs on active items and saved recycle snapshots."""
    provider = claims.get("provider")
    wikidata = claims.get("wikidata")
    if provider or wikidata:
        yield (
            """screen!='null' AND (
                (json_extract(screen,'$.provider')=? AND json_extract(screen,'$.tmdb_type') IS ?
                 AND json_extract(screen,'$.source_id')=?)
                OR CASE WHEN json_extract(screen,'$.provider')='Wikidata'
                        THEN json_extract(screen,'$.source_id')
                        ELSE json_extract(screen,'$.wikidata_id') END = ?)""",
            (*(provider or (None, None, None)), wikidata),
        )
    if imdb := claims.get("imdb"):
        yield (
            """(screen!='null' AND json_extract(screen,'$.imdb_id')=?) OR
                (url LIKE '%imdb.com%/title/tt%' AND imdb_title(url)=?) OR
                 EXISTS(SELECT 1 FROM json_each(identity,'$.sources') WHERE imdb_title(json_extract(value,'$.url'))=?)""",
            (imdb, imdb, imdb),
        )


def screen_item(db, claims, *, exclude_id=0):
    for predicate, values in screen_predicates(claims):
        found = db.execute(
            f"SELECT id FROM items WHERE id!=? AND ({predicate}) LIMIT 1",
            (exclude_id, *values),
        ).fetchone()
        if found:
            return found


def recycled_candidate(db, column, key, work_key, claims, keys):
    # Each agent deletion captures one item. Only title-only rows have a work_key.
    predicates = [f"{column}=?", "work_key=?"]
    params = [key, work_key]
    if keys:
        predicates.append(
            "EXISTS(SELECT 1 FROM json_each(work_claims_json(identity,url)) WHERE value IN (SELECT value FROM json_each(?)))"
        )
        params.append(json.dumps(keys))
    for predicate, values in screen_predicates(claims):
        predicates.append(predicate)
        params.extend(values)
    return db.execute(
        f"""WITH deleted AS (
            SELECT json_extract(data,'$.items[0].youtube_id') AS youtube_id,
                   json_extract(data,'$.items[0].url') AS url,
                   json_extract(data,'$.items[0].work_key') AS work_key,
                   json_extract(data,'$.items[0].identity') AS identity, json_extract(data,'$.items[0].screen') AS screen
            FROM recycle WHERE action='agent delete'
        ) SELECT 1 FROM deleted WHERE {" OR ".join(predicates)} LIMIT 1""",
        params,
    ).fetchone()


def candidate_details(db, policy, key, kind, candidate, group):
    if kind != "video" and not isinstance(candidate, MediaRecommendation):
        raise ValueError("Use direct YouTube video links.")
    column = "youtube_id" if kind == "video" else "url"
    existing = db.execute(f"SELECT id FROM items WHERE {column}=?", (key,)).fetchone()
    screen = getattr(candidate, "screen", None)
    creator = candidate.work_creator
    work = works.prepare(
        getattr(candidate, "identity", works.Identity()),
        media.classify(candidate.media_type, kind),
        key if kind == "page" else None,
        screen,
    )
    work.check_agent()
    keys = works.urls(work, key if kind == "page" else None)
    try:
        hit = works.find(db, keys)
    except works.AmbiguousMatch as exc:
        return [], str(exc), None, set()
    if existing and hit and existing[0] != hit[0]:
        return [], "The links belong to different saved items.", None, set()
    existing = existing or hit
    claims = screen_claims(screen, key)
    for source in work.sources:
        if imdb := imdb_title(source.url):
            claims["imdb"] = imdb
    identities = {key, *keys, *claims.items()}
    if not existing:
        existing = screen_item(db, claims)
    identity = media.work_key(
        media.classify(candidate.media_type, kind),
        candidate.title,
        candidate.creator,
        candidate.release_year,
        screen,
        work,
    )
    if not existing:
        existing = db.execute("SELECT id FROM items WHERE work_key=?", (identity,)).fetchone()
    topics = [tag_name(t) for t in candidate.topics]
    block = catalog.excluded(
        policy,
        key if kind == "video" else None,
        [candidate.channel, candidate.channel_id, creator],
        [
            candidate.title,
            candidate.reason,
            creator,
            group,
            *topics,
            *catalog.screen_topics(screen),
        ],
        site=catalog.source_site(kind == "video", key),
        channel_ids=(candidate.channel_id,),
        required_channels=(candidate.channel, candidate.channel_id)
        if kind == "video"
        else (creator,),
    )
    if not block:
        block = works.source_block(policy, work)
    if not block and not existing and recycled_candidate(db, column, key, identity, claims, keys):
        block = "In recycle bin"
    return topics, block, existing, identities


def add_membership(db, item_id, group_id):
    return bool(
        db.execute(
            "INSERT INTO memberships VALUES (?,?) ON CONFLICT DO NOTHING",
            (item_id, group_id),
        ).rowcount
    )


def group_scope(group_id: catalog.GroupScope):
    if group_id is None:
        return [], []
    if group_id == "ungrouped":
        return ["NOT EXISTS (SELECT 1 FROM memberships WHERE item_id=items.id)"], []
    return ["id IN (SELECT item_id FROM memberships WHERE group_id=?)"], [group_id]


def ensure_group(db, name):
    db.execute("INSERT INTO topics(name) VALUES (?) ON CONFLICT DO NOTHING", (name,))
    return dict(db.execute("SELECT * FROM topics WHERE name=?", (name,)).fetchone())


def insert_tags(db, item_id, tags, source):
    if not 1 <= len(tags) <= 25:
        raise ValueError("Send 1–25 tags at a time.")
    added = []
    for value in tags:
        name = tag_name(value)
        result = db.execute(
            """INSERT INTO item_tags(item_id,tag_key,name,source)
                             VALUES (?,?,?,?) ON CONFLICT(item_id,tag_key) DO NOTHING""",
            (item_id, name.casefold(), name, source),
        )
        if result.rowcount:
            added.append(name)
    return added


def check_schema(db):
    """Require the current schema without changing an existing database."""
    try:
        db.execute(
            "SELECT items.identity,work_claims.claim,work_claims.item_id FROM items,work_claims LIMIT 0"
        )
        db.execute("""SELECT items.youtube_id, items.screen, items.progress, items.media_type, items.creator, items.release_year, items.work_key, items.user_comment, items.favorite, items.feedback, items.revision, taste.data, taste.revision,
                      items.session_id, recommendation_sessions.mode, items.status, items.finished, items.corrections, items.transcript, items.agent,
                      items.edit_version, rules.rule_key, runtime.claim_until, runtime.metadata_version, runtime.overview_version,
                      runtime.epoch, credentials.digest, library_fts.content
                      FROM items, rules, runtime, credentials, library_fts, taste, recommendation_sessions LIMIT 0""")
        db.execute(
            "SELECT saved_views.id,saved_views.kind,saved_views.spec,saved_views.name,watch_later.item_id,watch_later.position,recycle.id,recycle.action,recycle.summary,recycle.data,recycle.created FROM saved_views, watch_later, recycle LIMIT 0"
        )
        db.execute(
            "SELECT discovery.controls,discovery.revision,discovery.indexed,discovery.generation,discovery.maintenance,discovery.wake_at,evidence.item_id,evidence.likes,evidence.favorites,evidence.preferences,evidence.strategy,embeddings.item_id,embedding_weights.item_id,embedding_weights.coordinate,embedding_weights.weight FROM discovery, evidence, embeddings, embedding_weights LIMIT 0"
        )
        db.execute(
            "SELECT browser_grants.credential_id,browser_grants.scope,playback.item_id,playback.seconds,playback.revision FROM browser_grants, playback LIMIT 0"
        )
    except sqlite3.OperationalError as exc:
        raise ValueError(
            "Cannot open this database with the current schema. "
            "Set YT_RECS_DB to a new file to start a fresh library."
        ) from exc


def initialize(db):
    db.execute("BEGIN IMMEDIATE")
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' LIMIT 1").fetchone():
        check_schema(db)
        catalog.ensure_history_index(db)
        semantics.ensure_update_triggers(db)
        return
    db.execute("""CREATE TABLE topics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE COLLATE NOCASE NOT NULL
    )""")
    db.execute("""CREATE TABLE recommendation_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        brief TEXT NOT NULL, mode TEXT NOT NULL, signals TEXT NOT NULL, model TEXT NOT NULL,
        created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    db.execute("""CREATE TABLE items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        youtube_id TEXT UNIQUE,
        url TEXT UNIQUE,
        kind TEXT NOT NULL CHECK(kind IN ('video','page','work')),
        media_type TEXT NOT NULL DEFAULT 'video',
        creator TEXT NOT NULL DEFAULT '',
        release_year INTEGER,
        screen TEXT NOT NULL DEFAULT 'null',
        identity TEXT NOT NULL DEFAULT '{}',
        progress TEXT NOT NULL DEFAULT 'null',
        work_key TEXT UNIQUE,
        title TEXT NOT NULL,
        reason TEXT NOT NULL,
        source TEXT NOT NULL CHECK(source IN ('owner','agent')),
        rating TEXT CHECK(rating IN ('like','neutral','dislike')),
        user_comment TEXT NOT NULL DEFAULT '',
        favorite INTEGER NOT NULL DEFAULT 0 CHECK(favorite IN (0,1)),
        feedback TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','in_progress','watched','dismissed')),
        finished TEXT CHECK(finished IS NULL OR (status='watched' AND finished IS date(finished))),
        agent TEXT,
        session_id INTEGER REFERENCES recommendation_sessions(id)
            CHECK(session_id IS NULL OR (source='agent' AND kind!='work')),
        channel_hint TEXT,
        channel_id_hint TEXT,
        corrections TEXT NOT NULL DEFAULT '{}',
        transcript TEXT,
        failure TEXT,
        edit_version INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0,
        created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        metadata TEXT NOT NULL DEFAULT '{}',
        metadata_status TEXT NOT NULL DEFAULT 'queued',
        last_attempt INTEGER,
        refreshed_at INTEGER,
        next_refresh INTEGER NOT NULL DEFAULT 0,
        CHECK((kind='video' AND youtube_id IS NOT NULL AND length(youtube_id)=11 AND url IS NULL)
           OR (kind='page' AND youtube_id IS NULL AND url IS NOT NULL)
           OR (kind='work' AND youtube_id IS NULL AND url IS NULL AND source='owner' AND length(trim(title))>0)),
        CHECK((kind='work')=(work_key IS NOT NULL))
    )""")
    db.execute("CREATE INDEX favorites ON items(created,id) WHERE favorite=1")
    db.execute("CREATE INDEX by_media ON items(media_type,id)")
    db.execute("CREATE INDEX by_session ON items(session_id,id)")
    db.execute("""CREATE TRIGGER remove_empty_session AFTER DELETE ON items
        WHEN OLD.session_id IS NOT NULL BEGIN
        DELETE FROM recommendation_sessions WHERE id=OLD.session_id
        AND NOT EXISTS(SELECT 1 FROM items WHERE session_id=OLD.session_id);
        END""")
    db.execute("CREATE INDEX refresh_order ON items(next_refresh)")
    db.execute("""CREATE TABLE memberships (
        item_id INTEGER REFERENCES items ON DELETE CASCADE,
        group_id INTEGER REFERENCES topics ON DELETE CASCADE,
        PRIMARY KEY(item_id,group_id)
    )""")
    db.execute("""CREATE TABLE item_tags (
        item_id INTEGER NOT NULL REFERENCES items ON DELETE CASCADE,
        tag_key TEXT NOT NULL,
        name TEXT NOT NULL,
        source TEXT NOT NULL CHECK(source IN ('owner','agent')),
        PRIMARY KEY(item_id,tag_key)
    )""")
    db.execute("CREATE INDEX by_group ON memberships(group_id,item_id)")
    db.execute("CREATE INDEX by_tag ON item_tags(tag_key,item_id)")
    db.execute("CREATE INDEX by_date ON items(created,id)")
    db.execute("CREATE INDEX queue_state ON items(metadata_status)")
    db.execute("""CREATE TRIGGER edited AFTER UPDATE OF rating,favorite,status,finished,progress,title,media_type,screen,identity,creator,release_year,user_comment,feedback,corrections,transcript
        ON items BEGIN UPDATE items SET edit_version=old.edit_version+1 WHERE id=new.id; END""")
    db.execute("CREATE INDEX by_source_date ON items(source,created,id)")
    works.install(db)
    catalog.install(db)
    organizer.install(db)
    discovery.install(db)
    access.install_browser(db)


def _check_private_file(path: Path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise PermissionError(
            f"Expected a private regular file owned by the current user: {path}. "
            "Stop all clients and check ownership and permissions, or set YT_RECS_DB to a new path."
        )


def prepare_database(path: Path, *, must_exist=False) -> Path:
    """Pin the checked path. Only create a private file for a new library."""
    if os.name == "posix":
        path = trusted_directory(path.parent, create=not must_exist) / path.name
        directory = path.parent.stat()
        if directory.st_uid != os.geteuid() or directory.st_mode & 0o022:
            raise PermissionError(
                f"Choose a directory you own without group or public write access: {path.parent}"
            )
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                _check_private_file(Path(str(path) + suffix))
            except FileNotFoundError:
                continue
    elif not must_exist:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not must_exist:
        try:
            path.touch(mode=0o600, exist_ok=False)
            return path
        except FileExistsError:
            pass
    if os.name == "posix":
        _check_private_file(path)
    return path


class Library:
    def __init__(self, path=None, *, must_exist=False):
        if path is None:
            from launch_guard import selected_database

            path, must_exist = selected_database()
        self._transaction = ContextVar("library_transaction", default=None)
        self.path = prepare_database(Path(path).absolute(), must_exist=must_exist)
        with self.connect() as db:
            initialize(db)

    @contextmanager
    def transaction(self, *, write=True):
        """Keep nested library operations on one connection until the caller exits."""
        with self.connect() as db:
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            token = self._transaction.set(db)
            try:
                yield db
            finally:
                self._transaction.reset(token)

    @contextmanager
    def connect(self):
        current = self._transaction.get()
        if current is not None:
            yield current
            return
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)
        db.row_factory = sqlite3.Row
        db.create_function(
            "has_transcript",
            1,
            lambda text: catalog.transcript_or_none(text) is not None,
            deterministic=True,
        )
        db.create_function(
            "screen_language_matches", 2, media.screen_language_matches, deterministic=True
        )
        db.create_function("work_claims_json", 2, works.claims_json, deterministic=True)
        db.create_function("source_name", 2, catalog.source_name, deterministic=True)
        db.create_function("manual_page", 1, works.manual_page, deterministic=True)
        db.create_function("imdb_title", 1, imdb_title, deterministic=True)
        db.create_function("youtube_channel_id", 1, catalog.youtube_channel_id, deterministic=True)
        db.create_function("matches_search", 2, catalog.matches_search, deterministic=True)
        db.create_function("shuffle", 2, catalog.shuffle, deterministic=True)
        db.create_function("title_key", 1, catalog.title_key, deterministic=True)
        db.create_function("fold", 1, lambda value: str(value or "").casefold(), deterministic=True)
        db.create_function(
            "channel_key",
            1,
            lambda value: catalog.rule_key("channel", value or ""),
            deterministic=True,
        )
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def groups(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM topics ORDER BY name")]

    def create_group(self, group: Group):
        with self.connect() as db:
            return ensure_group(db, group.name)

    def attach(self, item_id, group_id):
        with self.connect() as db:
            try:
                return {"added": add_membership(db, item_id, group_id)}
            except sqlite3.IntegrityError:
                raise ValueError("Unknown item or group.") from None

    def add_tags(self, item_id, tags, *, source):
        with self.connect() as db:
            try:
                return {"added": insert_tags(db, item_id, tags, source)}
            except sqlite3.IntegrityError:
                raise ValueError("Unknown item.") from None

    def list_tags(self, prefix, limit, offset):
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT min(name) AS name,count(*) AS uses FROM item_tags
                   WHERE instr(tag_key,?)=1 GROUP BY tag_key ORDER BY uses DESC,tag_key LIMIT ? OFFSET ?""",
                    (catalog.normalize_phrase(prefix).casefold(), limit, offset),
                )
            ]

    def check_candidates(self, videos, group_id=None):
        """Preview this ordered batch without reserving links or changing the catalog."""
        results = []
        accepted = set()
        with self.transaction(write=False) as db:
            group = group_name(db, group_id)
            policy = catalog.rules(db)
            batch = discovery.Batch(db)
            for video in videos:
                key, kind = normalize(video.url)
                topics, block, existing, identities = candidate_details(
                    db, policy, key, kind, video, group
                )
                repeated = not accepted.isdisjoint(identities)
                if not block and not existing and not repeated:
                    block = batch.consider(video, topics, kind)
                status = (
                    "blocked"
                    if block
                    else "known"
                    if existing
                    else "repeated"
                    if repeated
                    else "eligible"
                )
                if status == "eligible":
                    accepted.update(identities)
                results.append(
                    {
                        "url": link(key, kind),
                        "status": status,
                        "blocked": block,
                        "existing_id": existing[0] if existing else None,
                    }
                )
        return results

    def insert(
        self,
        entries,
        *,
        source,
        rating=None,
        group_id=None,
        tags=None,
        agent=None,
        candidates=None,
        fields=None,
        skip_known=False,
        strategy="",
    ):
        """Owner imports may re-rate known URLs. Agent duplicates are strict no-ops."""
        results = []
        with self.transaction() as db:
            group = group_name(db, group_id)
            policy = catalog.rules(db)
            batch = discovery.Batch(db) if candidates else None
            for index, (raw, title, reason) in enumerate(entries, 1):
                candidate = candidates[index - 1] if candidates else None
                details = candidate or fields or media.MediaFields()
                screen = details.screen if isinstance(details, media.MatchedMedia) else None
                if screen and candidate:
                    screen = media.ScreenDetails.model_validate(screen.model_dump())
                work = getattr(details, "identity", works.Identity())
                if raw is None and source == "owner":
                    kind = "work"
                    key = None
                else:
                    try:
                        key, kind = normalize(raw)
                    except ValueError as exc:
                        raise ValueError(f"Link {index}: {exc}") from None
                if kind == "page":
                    bind_imdb(screen, key)
                media_type = media.classify(details.media_type, kind, key)
                work = works.prepare(
                    work,
                    media_type,
                    key if kind == "page" else None,
                    screen,
                )
                if kind == "work":
                    key = media.work_key(
                        media_type,
                        title,
                        details.creator,
                        details.release_year,
                        screen,
                        work,
                    )
                if source == "agent" and (
                    rating is not None or (kind != "video" and not candidate)
                ):
                    raise ValueError("Agents can only add unrated recommendations.")
                column = IDENTITY_COLUMN[kind]
                topics = []
                saved = None
                if candidate:
                    topics, block, existing, _ = candidate_details(
                        db, policy, key, kind, candidate, group
                    )
                    if not block and existing:
                        results.append(
                            {"id": existing[0], "url": link(key, kind), "inserted": False}
                        )
                        continue
                    if not block:
                        block = batch.consider(candidate, topics, kind)
                    if block:
                        results.append(
                            {"url": link(key, kind), "inserted": False, "blocked": block}
                        )
                        continue
                else:
                    saved = claimed_item(db, kind, key, work, screen)
                if saved:
                    item_id, added = saved["id"], False
                else:
                    result = db.execute(
                        f"""
                        INSERT INTO items({column},kind,title,reason,source,rating,agent,channel_hint,channel_id_hint,
                                          media_type,creator,release_year,screen,identity,metadata_status)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT({column}) DO NOTHING
                    """,
                        (
                            key,
                            kind,
                            title,
                            reason,
                            source,
                            rating,
                            agent,
                            candidate.channel if candidate else None,
                            candidate.channel_id if candidate else None,
                            media_type,
                            details.creator.strip(),
                            details.release_year,
                            screen.model_dump_json() if screen else "null",
                            work.stored(),
                            "manual"
                            if kind == "work"
                            or (kind == "page" and (source == "agent" or works.manual_page(key)))
                            else "queued",
                        ),
                    )
                    added = bool(result.rowcount)
                    item_id = result.lastrowid if added else existing_item_id(db, kind, key, screen)
                if added and candidate:
                    discovery.record(db, item_id, candidate, strategy)
                if added and topics:
                    insert_tags(db, item_id, topics, "agent")
                if not added and skip_known:
                    results.append({"id": item_id, "url": link(key, kind), "inserted": False})
                    continue
                if not added and not saved and source == "owner":
                    works.validate_duplicate(db, item_id, work)
                if not added and source == "owner" and rating is not None:
                    db.execute("UPDATE items SET rating=? WHERE id=?", (rating, item_id))
                if group_id is not None and (added or source == "owner"):
                    add_membership(db, item_id, group_id)
                if tags and (added or source == "owner"):
                    insert_tags(db, item_id, tags, source)
                results.append({"id": item_id, "url": link(key, kind), "inserted": added})
        return results

    def items(
        self,
        *,
        sample=None,
        group_id=None,
        url=None,
        tag=None,
        filters=None,
        query_text=None,
        limit=None,
        offset=0,
        item_id=None,
        full=True,
        ids=None,
        include_defaults=False,
        hide_blocked=False,
    ):
        filters = filters or catalog.Filters()
        group_id = group_id if group_id is not None else filters.group_id
        tag = tag or filters.tag
        conditions, args = catalog.criteria(filters, query_text)
        if ids is not None:
            conditions.append("id IN (SELECT value FROM json_each(?))")
            args.append(json.dumps(ids))
        if item_id is not None:
            conditions.append("id=?")
            args.append(item_id)
        if hide_blocked:
            conditions.append("NOT " + catalog.BLOCKED_VIDEO)
        scope, values = group_scope(group_id)
        conditions.extend(scope)
        args.extend(values)
        if tag is not None:
            conditions.append("id IN (SELECT item_id FROM item_tags WHERE tag_key=?)")
            args.append(tag_name(tag).casefold())
        page_arg = None
        if url is not None:
            key, kind = normalize(url)
            conditions.append("youtube_id=?" if kind == "video" else "id=?")
            if kind == "page":
                page_arg = len(args)
            args.append(key)
        if sample is not None:
            conditions.append(
                "(favorite OR rating IS NOT NULL OR user_comment != '' OR feedback != '[]')"
            )
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        projection = (
            "*"
            if full
            else """id,edit_version,youtube_id,url,kind,media_type,screen,identity,progress,creator,release_year,title,reason,source,rating,favorite,created,
            feedback,metadata,metadata_status,last_attempt,refreshed_at,user_comment,status,finished,agent,session_id,channel_hint,
            channel_id_hint,corrections,failure,has_transcript(transcript) AS has_transcript"""
        )
        projection += f", {catalog.WORK_CREDIT} AS work_credit"
        if include_defaults:
            projection += f", {catalog.AUTOMATIC_METADATA} AS automatic_metadata"
        query = f"SELECT {projection} FROM items" + where + " ORDER BY id DESC"
        if sample is not None:
            # Round-robin across media types and ratings so sparse negative feedback stays visible.
            query = f"""
                SELECT {projection} FROM items JOIN (
                  SELECT id AS sampled_id, row_number() OVER (PARTITION BY rating ORDER BY within_type,random()) AS ordinal
                  FROM (SELECT id,rating,row_number() OVER (PARTITION BY rating,media_type ORDER BY random()) AS within_type
                        FROM items {where})
                  ORDER BY ordinal, random() LIMIT ?
                ) picked ON items.id=picked.sampled_id ORDER BY ordinal, random()
            """
            args.append(sample)
        elif limit is not None:
            query += " LIMIT ? OFFSET ?"
            args.extend([limit, offset])
        with self.transaction(write=False) as db:
            if page_arg is not None:
                # Resolve an alias and read its feedback from the same snapshot.
                owner = works.url_owner(db, args[page_arg])
                if owner is None:
                    return []
                args[page_arg] = owner[0]
            policy = catalog.rules(db)
            blocked_sites = [
                catalog.rule_key("site", rule["value"])
                for rule in policy
                if rule["kind"] == "site" and rule["preference"] == "exclude"
            ]
            rows = [dict(row) for row in db.execute(query, args)]
            by_id = {row["id"]: row for row in rows}
            discovery.explain(db, by_id)
            selected = (json.dumps(list(by_id)),)
            for row in rows:
                row.update(tags=[], groups=[])
            for item, name in db.execute(
                """SELECT item_id,name FROM item_tags
                    WHERE item_id IN (SELECT value FROM json_each(?)) ORDER BY tag_key""",
                selected,
            ):
                by_id[item]["tags"].append(name)
            groups = {}
            for item, group, name in db.execute(
                """SELECT item_id,group_id,name FROM memberships
                    JOIN topics ON topics.id=group_id WHERE item_id IN (SELECT value FROM json_each(?))
                    ORDER BY group_id""",
                selected,
            ):
                groups[group] = name
                by_id[item]["groups"].append(group)
            for row in rows:
                if full:
                    row["transcript"] = catalog.transcript_or_none(row["transcript"])
                row.pop("ordinal", None)
                row.pop("sampled_id", None)
                row.pop("next_refresh", None)
                row.pop("work_key", None)
                row["favorite"] = bool(row["favorite"])
                row["feedback"] = json.loads(row["feedback"])
                row["screen"] = json.loads(row["screen"])
                row["identity"] = json.loads(row["identity"])
                row["progress"] = json.loads(row["progress"])
                row["metadata"] = json.loads(row["metadata"])
                row["corrections"] = json.loads(row["corrections"])
                meta = row["metadata"]
                if row["channel_hint"]:
                    meta["channel"] = meta.get("channel") or row["channel_hint"]
                if row["channel_id_hint"]:
                    meta["channel_id"] = meta.get("channel_id") or row["channel_id_hint"]
                # Only corrected fields need a second value for the owner's reset button.
                if include_defaults and row["corrections"]:
                    row["defaults"] = {key: meta.get(key) for key in row["corrections"]}
                meta.update(row["corrections"])
                if row["youtube_id"]:
                    row["url"] = link(row["youtube_id"], "video")
                sources = row["identity"].get("sources", [])
                row["primary_url"] = next(
                    (s["url"] for s in sources if s.get("primary")),
                    row["url"] or (sources[0]["url"] if sources else None),
                )
                site = catalog.source_site(row["youtube_id"], row["url"])
                row["site"] = site if can_block_site(site) else None
                # The first exclusion reason can hide a matching site rule.
                row["site_blocked"] = bool(site) and any(
                    catalog.site_matches(site, domain) for domain in blocked_sites
                )
                row["excluded"] = catalog.saved_exclusion(
                    policy,
                    row["youtube_id"],
                    row["title"],
                    row["reason"],
                    meta,
                    [row["channel_hint"], row["channel_id_hint"], row["work_credit"]],
                    row["tags"],
                    [groups[i] for i in row["groups"]],
                    site=site,
                    match_topics=catalog.screen_topics(row["screen"]),
                    sources=sources,
                )
            return rows

    def owner_change(self, sql, args):
        with self.connect() as db:
            if not db.execute(sql, args).rowcount:
                raise ValueError("Entry no longer exists. Refresh the library.")
