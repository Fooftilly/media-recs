"""Catalog schema, full-text projection and explicit recommendation policy."""

import hashlib
import json
import re
import unicodedata
from datetime import date
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

from media import READING, MediaFilter, ReviewStatus, ScreenMatch
from taste import CHOICES

# Agent pages require an explicit owner request. Title-only works skip the link queue.
AUTOMATIC_METADATA = "(kind='video' OR (kind='page' AND source='owner' AND NOT manual_page(url)))"

# Only read queries accept the virtual Ungrouped section.
GroupScope = int | Literal["ungrouped"] | None


def set_status(db, item, status):
    """Date a completion once, on the owner's calendar. Any other status has no date."""
    return db.execute(
        """UPDATE items SET status=:status, finished=CASE WHEN :status!='watched' THEN NULL
           WHEN status='watched' THEN finished ELSE date('now','localtime') END WHERE id=:id""",
        {"id": item, "status": status},
    )


def source_name(youtube_id, url):
    """Group lookups by the site that answers them. Also a deterministic SQL function."""
    if youtube_id:
        return "youtube.com"
    return (urlsplit(url or "").hostname or "").rstrip(".").removeprefix("www.")


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    feedback_reason: str | None = Field(default=None, max_length=60)
    favorite: bool | None = None
    rating: Literal["like", "neutral", "dislike", "unrated"] | None = None
    kind: Literal["video", "page", "work"] | None = None
    media_type: MediaFilter | None = None
    music_unit: Literal["album", "release", "track"] | None = None
    status: ReviewStatus | None = None
    channel: str | None = None
    since: date | None = None
    until: date | None = None
    date_field: Literal["added", "published", "finished"] = "added"
    group_id: GroupScope = None
    tag: str | None = None
    tags_all: str = Field(default="", max_length=1525)
    tags_any: str = Field(default="", max_length=1525)
    tags_none: str = Field(default="", max_length=1525)
    min_minutes: int | None = Field(
        default=None,
        ge=1,
        le=1440,
        description="Minimum saved duration in minutes, inclusive, for any media type with or without a link.",
    )
    max_minutes: int | None = Field(
        default=None,
        ge=1,
        le=1440,
        description="Maximum saved duration in minutes, inclusive, for any media type with or without a link.",
    )
    language: str | None = Field(default=None, max_length=64)
    live_status: Literal["not_live", "is_live", "is_upcoming", "was_live", "post_live"] | None = (
        None
    )
    captions: Literal["saved", "missing"] | None = None
    transcript_text: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def valid_range(self):
        if self.feedback_reason is not None and self.feedback_reason not in CHOICES:
            raise ValueError("Choose a known feedback reason.")
        if self.min_minutes and self.max_minutes and self.min_minutes > self.max_minutes:
            raise ValueError("Minimum duration cannot exceed maximum duration.")
        return self


class Rule(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    kind: Literal["video", "channel", "topic", "site"]
    value: str = Field(min_length=1, max_length=2083)
    preference: Literal["exclude", "prefer", "avoid"] = "exclude"


def ensure_history_index(db):
    db.execute(
        "CREATE INDEX IF NOT EXISTS mcp_history ON history(id) WHERE operation != 'save_video'"
    )


def install(db):
    db.execute("""CREATE TABLE taste(
        id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL, revision INTEGER NOT NULL)""")
    db.execute("INSERT INTO taste VALUES(1,'{}',0)")
    db.execute("""CREATE TABLE rules(
        id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, value TEXT, preference TEXT,
        rule_key TEXT NOT NULL, UNIQUE(kind,rule_key))""")
    db.execute("""CREATE TABLE settings(
        id INTEGER PRIMARY KEY CHECK(id=1), automatic INTEGER NOT NULL,
        days INTEGER NOT NULL, retry_hours INTEGER NOT NULL)""")
    db.execute("INSERT INTO settings VALUES(1,1,7,24)")
    db.execute("""CREATE TABLE credentials(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE COLLATE NOCASE,
        digest TEXT UNIQUE, created TEXT DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE TABLE history(
        id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT, operation TEXT, outcome TEXT,
        created TEXT DEFAULT CURRENT_TIMESTAMP)""")
    ensure_history_index(db)
    db.execute("""CREATE TABLE runtime(
        id INTEGER PRIMARY KEY CHECK(id=1), active INTEGER, claim_until INTEGER DEFAULT 0,
        metadata_version INTEGER DEFAULT 0, overview_version INTEGER NOT NULL DEFAULT 0,
        epoch INTEGER DEFAULT 0)""")
    db.execute("INSERT INTO runtime(id) VALUES(1)")
    db.execute("""CREATE TRIGGER metadata_changed AFTER UPDATE OF metadata,metadata_status ON items
        BEGIN UPDATE runtime SET metadata_version=metadata_version+1; END""")
    # The overview and page can change through MCP or another process without a browser event.
    # Keep the counter transactional and independent of metadata-only updates.
    overview_events = {
        "taste": ["UPDATE"],
        "items": [
            "INSERT",
            "UPDATE OF rating,favorite,status,finished,progress,title,media_type,screen,identity,creator,release_year,user_comment,feedback,corrections,transcript,created",
            "DELETE",
        ],
        **{
            table: ["INSERT", "UPDATE", "DELETE"]
            for table in ("topics", "memberships", "item_tags", "rules", "credentials", "history")
        },
    }
    for table, events in overview_events.items():
        for event in events:
            db.execute(f"""CREATE TRIGGER overview_{table}_{event.split()[0]} AFTER {event} ON {table}
                BEGIN UPDATE runtime SET overview_version=overview_version+1; END""")
    db.execute(
        "CREATE VIRTUAL TABLE library_fts USING fts5(content,tokenize='unicode61 remove_diacritics 2')"
    )
    db.execute("""CREATE VIEW documents AS
        SELECT i.id, i.title||' '||i.media_type||' '||i.creator||' '||coalesce(i.release_year,'')||' '||i.user_comment||' '||i.feedback||' '||i.reason||' '||
        coalesce((SELECT group_concat(value,' ') FROM json_each(i.screen)),'')||' '||
        coalesce((SELECT group_concat(atom,' ') FROM json_tree(i.identity) WHERE type='text'),'')||' '||coalesce(i.channel_hint,'')||' '||coalesce(i.transcript,'')||' '||
        coalesce((SELECT group_concat(value,' ') FROM json_each(json_patch(i.metadata,i.corrections))
                  WHERE key IN ('title','channel','author','description','categories','tags')),'')
        ||' '||coalesce((SELECT group_concat(name,' ') FROM item_tags WHERE item_id=i.id),'') AS content
        FROM items i""")
    for table, column, events in [
        (
            "items",
            "id",
            [
                "INSERT",
                "UPDATE OF title,media_type,screen,identity,creator,release_year,user_comment,feedback,metadata,corrections,transcript,channel_hint",
                "DELETE",
            ],
        ),
        ("item_tags", "item_id", ["INSERT", "UPDATE", "DELETE"]),
    ]:
        for event in events:
            ref = ("old" if event == "DELETE" else "new") + "." + column
            db.execute(f"""CREATE TRIGGER index_{table}_{event.split()[0]} AFTER {event} ON {table}
                BEGIN DELETE FROM library_fts WHERE rowid={ref};
                INSERT INTO library_fts(rowid,content) SELECT id,content FROM documents WHERE id={ref}; END""")


def search_words(query):
    """Keep trailing combining marks with the base letter. Underscores split tokens."""
    words = []
    word = []
    for ch in unicodedata.normalize("NFC", query):
        if ch.isalnum() or (word and unicodedata.category(ch) == "Mn"):
            word.append(ch)
        elif word:
            words.append("".join(word))
            word = []
    if word:
        words.append("".join(word))
    return words


ACCENTS = re.compile("[\u0300-\u036f]")
STROKES = str.maketrans("đłø", "dlo")
SEPARATOR = "\x1f"
QUOTES = "\"'“”„‘’«»,;:.!?()[]"


def plain(value):
    """Fold case and Latin, Greek and Cyrillic diacritics. Keep punctuation and other marks."""
    text = str(value or "").casefold()
    if text.isascii():
        return text
    text = ACCENTS.sub("", unicodedata.normalize("NFD", text)).translate(STROKES)
    return unicodedata.normalize("NFC", text)


@lru_cache(maxsize=64)
def search_terms(query):
    words = [plain(word.strip(QUOTES)) for word in query.split()]
    # Match the start of a word. One term must not match inside unrelated words.
    return plain(query.strip()), [
        re.compile(r"(?<![^\W_])" + re.escape(word)) for word in words if word
    ]


def matches_search(text, query):
    """Find the literal query in one field, or every word anywhere in the record."""
    phrase, words = search_terms(query)
    text = plain(text)
    return bool(phrase) and (
        phrase in text or bool(words) and all(word.search(text) for word in words)
    )


# Owner corrections and typed titles win over page metadata and catalog matches.
SAVED_TITLE = """coalesce(nullif(trim(title),''),json_extract(corrections,'$.title'),
    json_extract(metadata,'$.title'),json_extract(screen,'$.title'))"""


def shuffle(seed, item):
    return hashlib.blake2b(f"{seed}:{item}".encode(), digest_size=8).digest()


def title_key(title):
    return normalize_phrase(title or "").casefold()


def same_titles(db, media_type, title, *, exclude=None):
    """Titles can suggest a duplicate, never prove it. Return up to three saved items."""
    if not (key := title_key(title)):
        return []
    return [
        row[0]
        for row in db.execute(
            f"""SELECT id FROM items WHERE media_type=? AND title_key({SAVED_TITLE})=?
            AND id IS NOT ? ORDER BY id LIMIT 3""",
            (media_type, key, exclude),
        )
    ]


def transcript_or_none(text):
    """Preserve formatting when a transcript contains non-whitespace text."""
    return text if text and not text.isspace() else None


# Trailer length and language describe the link, not the work.
SCREEN_WORK = "screen != 'null'"
DURATION = f"""CASE WHEN {SCREEN_WORK} THEN json_extract(screen,'$.runtime_minutes')*60
    WHEN json_type(identity,'$.music')='object' THEN json_extract(identity,'$.music.length_ms')/1000.0
    ELSE coalesce(json_extract(corrections,'$.duration_seconds'),json_extract(metadata,'$.duration_seconds')) END"""


WORK_DATE = """CASE WHEN json_type(identity,'$.paper')='object'
    THEN coalesce(json_extract(identity,'$.paper.published'),'')
    WHEN json_type(identity,'$.music')='object'
    THEN coalesce(nullif(printf('%04d',json_extract(identity,'$.music.year')),'0000'),'') END"""


def criteria(filters, query):
    from library import tag_name

    tests, args = [], []
    if filters.media_type == "reading":
        tests.append("media_type IN (SELECT value FROM json_each(?))")
        args.append(json.dumps(READING))
    elif filters.media_type:
        tests.append("media_type=?")
        args.append(filters.media_type)
    if filters.music_unit:
        tests.append("media_type='music' AND json_extract(identity,'$.unit')=?")
        args.append(filters.music_unit)
    if filters.feedback_reason:
        tests.append("? IN (SELECT value FROM json_each(feedback))")
        args.append(filters.feedback_reason)
    if filters.favorite is not None:
        tests.append("favorite=?")
        args.append(filters.favorite)
    for key in ("kind", "status", "rating", "session_id"):
        value = getattr(filters, key)
        if value == "unrated":
            tests.append("rating IS NULL")
        elif value:
            tests.append(key + "=?")
            args.append(value)
    meta = "json_patch(metadata,corrections)"
    for mode in ("tags_all", "tags_any", "tags_none"):
        values = sorted(
            {tag_name(t).casefold() for t in getattr(filters, mode).split(",") if t.strip()}
        )
        if not values:
            continue
        if len(values) > 25:
            raise ValueError("Use up to 25 tags per filter.")
        match = (
            "SELECT count(*) FROM item_tags WHERE item_id=items.id AND tag_key IN ("
            + ",".join("?" for _ in values)
            + ")"
        )
        op = {"tags_all": f"={len(values)}", "tags_any": ">0", "tags_none": "=0"}[mode]
        tests.append(f"({match}){op}")
        args.extend(values)
    phrase = (filters.transcript_text or "").strip()
    if filters.live_status or filters.captions or phrase:
        tests.append("kind='video'")
    for op, minutes in [(">=", filters.min_minutes), ("<=", filters.max_minutes)]:
        if minutes:
            tests.append(f"{DURATION}{op}?")
            args.append(minutes * 60)
    if language := (filters.language or "").strip().casefold().replace("_", "-"):
        # Match en and en-GB for en, without treating user punctuation as SQL wildcards.
        tests.append(f"""CASE WHEN {SCREEN_WORK} THEN
            screen_language_matches(json_extract(screen,'$.language'),?)
            OR ? IN (SELECT value FROM json_each(screen,'$.language_codes'))
            WHEN json_type(identity,'$.paper')='object' THEN
                screen_language_matches(json_extract(identity,'$.paper.language'),?)
            WHEN json_type(identity,'$.book')='object' THEN
                EXISTS(SELECT 1 FROM json_each(identity,'$.book.languages') WHERE screen_language_matches(value,?))
            ELSE instr(replace(fold(trim(json_extract({meta},'$.language'))),'_','-')||'-',?)=1 END""")
        args.extend([language, language, language, language, language + "-"])
    if filters.live_status:
        tests.append(f"json_extract({meta},'$.live_status')=?")
        args.append(filters.live_status)
    if filters.captions:
        tests.append("has_transcript(transcript)=?")
        args.append(filters.captions == "saved")
    if phrase:
        tests.append("transcript IS NOT NULL AND instr(fold(transcript),?)")
        args.append(phrase.casefold())
    if filters.channel:
        tests.append(f"""(channel_key(?)=channel_key({channel_field("channel")})
                       OR ?={channel_field("channel_id")})""")
        args.extend([filters.channel, filters.channel.strip()])
    for op, day in [(">=", filters.since), ("<=", filters.until)]:
        if day:
            if filters.date_field == "added":
                tests.append(f"date(created){op}?")
            elif filters.date_field == "finished":
                tests.append(f"finished{op}?")
            else:
                # A partial date matches any overlapping day in its month or year.
                tests.append(f"""CASE WHEN {WORK_DATE} IS NOT NULL
                    THEN nullif({WORK_DATE},''){op}substr(?,1,length({WORK_DATE}))
                    ELSE date(json_extract({meta},'$.published')){op}? END""")
                args.append(day.isoformat())
            args.append(day.isoformat())
    if query is not None:
        words = search_words(query)
        if not 1 <= len(words) <= 32 or len(query) > 500:
            raise ValueError("Search with 1–32 words.")
        tests.append("id IN (SELECT rowid FROM library_fts WHERE library_fts MATCH ?)")
        args.append(" AND ".join(f'"{word}"*' for word in words))
    return tests, args


def rules(db):
    return [
        dict(row) for row in db.execute("SELECT id,kind,value,preference FROM rules ORDER BY id")
    ]


def normalize_phrase(value):
    return unicodedata.normalize("NFC", " ".join(value.split()))


def publisher_field(field: Literal["channel", "channel_id"]):
    """Apply a hint to missing metadata first. Owner corrections can clear either field."""
    return f"""nullif(coalesce(json_extract(corrections,'$.{field}'),
        nullif(json_extract(metadata,'$.{field}'),''),{field}_hint),'')"""


# A work credit can fall back to a matched director. It never supplies a YouTube uploader.
OWNER_CREDIT = "CASE WHEN channel_key(creator) != '' THEN creator END"
WORK_CREDIT = f"""coalesce({OWNER_CREDIT}, CASE WHEN media_type IN ('film','documentary')
    THEN nullif(json_extract(screen,'$.director'),'')
    WHEN media_type='tv_show' THEN nullif(json_extract(screen,'$.created_by'),'')
    WHEN media_type='music' THEN json_extract(identity,'$.music.artists[0].name')
    WHEN media_type='paper' THEN json_extract(identity,'$.paper.authors[0]')
    WHEN media_type='book' THEN json_extract(identity,'$.book.authors[0]') END)"""


def channel_field(field: Literal["channel", "channel_id"]):
    source = publisher_field(field)
    if field == "channel_id":
        # A publisher hint on a page is not a stable ID for its author.
        return f"CASE WHEN kind='video' THEN {source} END"
    author = "nullif(coalesce(json_extract(corrections,'$.author'),json_extract(metadata,'$.author')),'')"
    return f"""CASE WHEN kind='video' THEN coalesce({source},{OWNER_CREDIT})
               ELSE coalesce({WORK_CREDIT},{author},{source}) END"""


CHANNEL_IDENTITY = f"coalesce('id:'||{channel_field('channel_id')},'name:'||channel_key({channel_field('channel')}))"


CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")
YOUTUBE_DOMAINS = ("youtube.com", "youtu.be", "youtube-nocookie.com")


def youtube_channel_id(value):
    value = value.strip() if isinstance(value, str) else ""
    return value if CHANNEL_ID.fullmatch(value) else None


# Apply ID blocks before counting, paging or ranking. A creator-name or
# site exclusion alone must not hide other channels or web publishers.
BLOCKED_VIDEO = f"""(items.kind='video' AND EXISTS(
    SELECT 1 FROM rules AS blocked WHERE blocked.kind='channel'
    AND blocked.preference='exclude' AND blocked.rule_key IN (
        youtube_channel_id({publisher_field("channel_id")}),
        youtube_channel_id(items.channel_id_hint))))"""


def source_site(video, url):
    """Use the host of the normalized link. All supported video links share one site."""
    if video:
        return "youtube.com"
    if not url:
        return None
    host = urlsplit(url).hostname.rstrip(".")
    if ":" in host:
        return f"[{host}]"
    while host.startswith("www.") and host.count(".") >= 2:
        host = host[4:]
    if host in YOUTUBE_DOMAINS or host in {"m.youtube.com", "music.youtube.com"}:
        return "youtube.com"
    return host


def site_matches(host, domain):
    # A YouTube-wide rule covers every alias tree. Keep narrower rules on
    # their original host so news.youtu.be never also blocks news.youtube.com.
    domains = YOUTUBE_DOMAINS if domain == "youtube.com" else (domain,)
    return any(host == root or host.endswith("." + root) for root in domains)


def rule_key(kind, value):
    value = value.strip()
    if kind == "video" or (kind == "channel" and CHANNEL_ID.fullmatch(value)):
        return value
    return normalize_phrase(value).casefold()


def excluded(policy, video, channels, topics, *, site, channel_ids, required_channels=()):
    valid_ids = {key for v in channel_ids if (key := youtube_channel_id(v))}
    names = {rule_key("channel", v) for v in channels if v}
    texts = [rule_key("topic", str(v)) for v in topics if v]
    for rule in policy:
        if rule["preference"] != "exclude":
            continue
        kind = rule["kind"]
        value = rule_key(kind, rule["value"])
        if kind == "video" and video == value:
            return "Excluded video"
        if kind == "site" and site and site_matches(site, value):
            return "Excluded site"
        if kind == "channel":
            if CHANNEL_ID.fullmatch(value):
                if video and required_channels and not valid_ids:
                    return "Supply a valid YouTube channel ID to check exclusions"
                if value in valid_ids:
                    return "Excluded channel"
                continue
            if not all(required_channels):
                return (
                    "Supply channel and channel_id to check exclusions"
                    if len(required_channels) > 1
                    else "Supply creator to check exclusions"
                )
            if value in names:
                return "Excluded channel"
        if kind == "topic" and any(
            re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text) for text in texts
        ):
            return "Excluded topic"
    return None


# Project only exclusion fields during ranking. A match can contain thousands
# of watched episodes that the eligibility check does not need.
SCREEN_TOPIC_FIELDS = ("title", "original_title", "genres")
SCREEN_TOPICS_SQL = (
    "json_extract(screen," + ",".join(f"'$.{field}'" for field in SCREEN_TOPIC_FIELDS) + ")"
)


def screen_topics(screen: ScreenMatch | dict | None):
    if not screen:
        return ()
    if isinstance(screen, ScreenMatch):
        return tuple(getattr(screen, field) for field in SCREEN_TOPIC_FIELDS)
    return tuple(screen.get(field) for field in SCREEN_TOPIC_FIELDS)


def source_exclusion(policy, sources):
    for rule in policy:
        if (
            rule["kind"] == "site"
            and rule["preference"] == "exclude"
            and any(
                site_matches(source_site(False, s["url"]), rule_key("site", rule["value"]))
                for s in sources
            )
        ):
            return "Excluded site"


def saved_exclusion(
    policy, video, title, reason, meta, credits, tags, groups, *, site, match_topics, sources=()
):
    """Use the same exclusion inputs for hydrated cards and learning-path eligibility."""
    channel_hint, channel_id_hint, creator = credits
    if not video and not (creator or "").strip():
        creator = meta.get("author")
    return excluded(
        policy,
        video,
        [meta.get("channel"), meta.get("channel_id"), channel_hint, channel_id_hint, creator],
        [
            title,
            reason,
            creator,
            meta.get("title"),
            *tags,
            *(meta.get("tags") or []),
            *groups,
            *match_topics,
        ],
        site=site,
        channel_ids=(meta.get("channel_id"), channel_id_hint),
    ) or source_exclusion(policy, sources)


def saved_eligibility(db):
    """Apply live exclusions before ranking related works or learning paths."""
    policy = [rule for rule in rules(db) if rule["preference"] == "exclude"]

    if not policy:
        return "1"

    def eligible(video, url, title, reason, meta, credits, tags, groups, match_topics, sources):
        return not saved_exclusion(
            policy,
            video,
            title,
            reason,
            json.loads(meta),
            json.loads(credits),
            json.loads(tags),
            json.loads(groups),
            site=source_site(video, url),
            match_topics=json.loads(match_topics),
            sources=json.loads(sources or "[]"),
        )

    db.create_function("saved_eligible", 10, eligible, deterministic=True)
    return f"""saved_eligible(youtube_id,url,title,reason,json_patch(metadata,corrections),
                   json_array(channel_hint,channel_id_hint,{WORK_CREDIT}),
                   (SELECT json_group_array(name) FROM item_tags WHERE item_id=items.id),
                   (SELECT json_group_array(name) FROM memberships JOIN topics ON topics.id=group_id
                    WHERE item_id=items.id), {SCREEN_TOPICS_SQL}, json_extract(identity,'$.sources'))"""


def compact(item):
    data = {
        key: item[key]
        for key in (
            "id",
            "url",
            "kind",
            "media_type",
            "creator",
            "release_year",
            "title",
            "rating",
            "favorite",
            "status",
            "finished",
            "tags",
            "groups",
            "user_comment",
            "feedback",
            "agent",
            "session_id",
            "created",
            "metadata_status",
            "excluded",
            "has_transcript",
        )
    }
    if item.get("identity"):
        data["identity"] = dict(item["identity"])
        if paper := item["identity"].get("paper"):
            data["identity"]["paper"] = {k: v for k, v in paper.items() if k != "abstract"}
        if book := item["identity"].get("book"):
            data["identity"]["book"] = {k: v for k, v in book.items() if k != "description"}
        data["primary_url"] = item["primary_url"]
    if item.get("screen"):
        data["screen"] = {
            k: v
            for k, v in item["screen"].items()
            if k not in {"overview", "poster_path", "seasons", "watched_episodes"} and v
        }
        if watched := item["screen"].get("watched_episodes"):
            data["screen"]["episodes_watched"] = len(watched)
    if "evidence" in item:
        data["evidence"] = item["evidence"]
    data["metadata"] = {
        k: item["metadata"][k]
        for k in (
            "title",
            "channel",
            "channel_id",
            "published",
            "duration_seconds",
            "author",
            "language",
        )
        if item["metadata"].get(k) is not None
    }
    data["truncated"] = (
        len(item["user_comment"]) > 400
        or len(item["reason"]) > 180
        or len(item["tags"]) > 16
        or len(item["groups"]) > 16
    )
    data["user_comment"] = data["user_comment"][:400]
    data["reason"] = item["reason"][:180]
    data["tags"] = data["tags"][:16]
    data["groups"] = data["groups"][:16]
    return data


def validate_corrections(corrections):
    allowed = {
        "title",
        "description",
        "channel",
        "channel_id",
        "author",
        "language",
        "published",
        "duration_seconds",
    }
    for key, value in corrections.items():
        if key not in allowed or len(str(value)) > 5000:
            raise ValueError("Invalid correction field or length.")
        if key == "duration_seconds":
            if type(value) is not int or value < 0:
                raise ValueError("Duration must be a nonnegative integer.")
        elif not isinstance(value, str):
            raise ValueError("Use text for metadata fields.")
