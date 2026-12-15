"""Recommendation controls, evidence and feedback patterns. No network access."""

import json
import re
from collections import Counter, defaultdict

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field

import catalog
import semantics
from media import classify
from taste import NEGATIVE, REASONS, effective_profile


class Controls(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    channel_limit: int = Field(default=0, ge=0, le=25)
    topic_limit: int = Field(default=0, ge=0, le=25)
    channel_days: int = Field(default=0, ge=0, le=365)
    topic_days: int = Field(default=0, ge=0, le=365)


def install(db):
    db.execute("""CREATE TABLE discovery(
        id INTEGER PRIMARY KEY CHECK(id=1), controls TEXT DEFAULT '{}',
        revision INTEGER DEFAULT 0, indexed TEXT, generation INTEGER DEFAULT 0)""")
    db.execute("INSERT INTO discovery(id) VALUES(1)")
    db.execute("""CREATE TABLE evidence(
        item_id INTEGER PRIMARY KEY REFERENCES items ON DELETE CASCADE,
        likes TEXT, favorites TEXT, preferences TEXT, strategy TEXT)""")
    db.execute("""CREATE TRIGGER discovery_change AFTER UPDATE OF controls,indexed ON discovery
        BEGIN UPDATE runtime SET overview_version=overview_version+1; END""")
    semantics.install(db)


def controls(db):
    return Controls.model_validate_json(db.execute("SELECT controls FROM discovery").fetchone()[0])


class Batch:
    """Use the same policy for preview and save. Count only accepted picks."""

    def __init__(self, db):
        self.db = db
        self.config = controls(db)
        self.channels = Counter()
        self.topics = Counter()
        # Freeze the history boundary so today's batch doesn't cool itself down.
        self.last = db.execute("SELECT coalesce(max(id),0) FROM items").fetchone()[0]

    def consider(self, v, tags, kind):
        c = self.config
        channels = {
            catalog.rule_key("channel", key)
            for key in (v.channel_id, v.channel, v.work_creator)
            if key
        }
        topics = {tag.casefold() for tag in tags}
        if c.channel_limit or c.channel_days:
            if kind == "video" and (
                not v.channel or not catalog.CHANNEL_ID.fullmatch(v.channel_id or "")
            ):
                return "Supply channel and a valid channel_id for diversity checks"
            if kind == "page" and not (v.work_creator or v.channel):
                return "Supply a creator or publisher for diversity checks"
        if (c.topic_limit or c.topic_days) and not topics:
            return "Supply topics for diversity checks"
        if c.channel_limit and any(self.channels[k] >= c.channel_limit for k in channels):
            return "Channel batch limit"
        if c.topic_limit and any(self.topics[k] >= c.topic_limit for k in topics):
            return "Topic batch limit"
        if (
            c.channel_days
            and self.db.execute(
                f"""WITH names AS (SELECT value FROM json_each(?))
              SELECT 1 FROM items WHERE id<=? AND items.source='agent' AND created>=datetime('now',?)
              AND (channel_key({catalog.WORK_CREDIT}) IN names OR
                   channel_key({catalog.channel_field("channel")}) IN names OR
                   channel_key({catalog.publisher_field("channel")}) IN names OR
                   channel_key({catalog.publisher_field("channel_id")}) IN names) LIMIT 1""",
                (json.dumps(sorted(channels)), self.last, f"-{c.channel_days} days"),
            ).fetchone()
        ):
            return "Channel cooldown"
        if (
            c.topic_days
            and self.db.execute(
                """SELECT 1 FROM items JOIN item_tags ON item_id=id
             WHERE id<=? AND items.source='agent' AND created>=datetime('now',?)
             AND tag_key IN (SELECT value FROM json_each(?)) LIMIT 1""",
                (self.last, f"-{c.topic_days} days", json.dumps(sorted(topics))),
            ).fetchone()
        ):
            return "Topic cooldown"
        if v.inspired_by:
            ids = set(v.inspired_by)
            if self.db.execute(
                f"""SELECT count(*) FROM items WHERE (rating='like' OR (favorite AND rating IS NOT 'dislike'))
                AND status!='dismissed' AND NOT {catalog.BLOCKED_VIDEO} AND id IN (SELECT value FROM json_each(?))""",
                (json.dumps(sorted(ids)),),
            ).fetchone()[0] != len(ids):
                return "Reference only visible, non-dismissed likes or favorites without a dislike"
        if v.preferences_used:
            profile = effective_profile(self.db, classify(v.media_type, kind), tags)
            if any(
                k == "overrides" or not profile.get(k) or profile[k] == "any"
                for k in v.preferences_used
            ):
                return "Reference only populated taste fields"
        self.channels.update(channels)
        self.topics.update(topics)


def record(db, item, v, strategy):
    favorites = (
        {
            r[0]
            for r in db.execute(
                "SELECT id FROM items WHERE favorite=1 AND id IN (SELECT value FROM json_each(?))",
                (json.dumps(v.inspired_by),),
            )
        }
        if v.inspired_by
        else set()
    )
    refs = list(dict.fromkeys(v.inspired_by))
    db.execute(
        "INSERT INTO evidence VALUES(?,?,?,?,?)",
        (
            item,
            json.dumps([i for i in refs if i not in favorites]),
            json.dumps([i for i in refs if i in favorites]),
            json.dumps(list(dict.fromkeys(v.preferences_used))),
            strategy,
        ),
    )


def explain(db, by_id):
    args = (json.dumps(list(by_id)),)
    for item, prefs, strategy in db.execute(
        "SELECT item_id,preferences,strategy FROM evidence WHERE item_id IN (SELECT value FROM json_each(?))",
        args,
    ):
        by_id[item]["evidence"] = dict(
            preferences=json.loads(prefs), likes=[], favorites=[], strategy=strategy
        )
    for field in ("likes", "favorites"):
        for item, ref, title in db.execute(
            f"""SELECT item_id,items.id,coalesce(nullif(title,''),json_extract(json_patch(metadata,corrections),'$.title'),url,youtube_id)
        FROM evidence JOIN json_each({field}) refs JOIN items ON items.id=refs.value
        WHERE item_id IN (SELECT value FROM json_each(?)) AND NOT {catalog.BLOCKED_VIDEO} ORDER BY item_id,refs.key""",
            args,
        ):
            by_id[item]["evidence"][field].append(dict(id=ref, title=title))


def content_format(media_type, title, live_status):
    if media_type != "video":
        return media_type.replace("_", " ").title()
    if live_status in {"is_live", "post_live", "was_live"}:
        return "Livestream"
    for name, pattern in (
        ("Tutorial", "how to|tutorial|walkthrough|step by step|guide"),
        ("Conversation", "interview|podcast|conversation"),
        ("Talk", "lecture|conference|keynote"),
        ("Review", "review|comparison"),
        ("Documentary", "documentary"),
    ):
        if re.search(r"\b(?:" + pattern + r")\b", title, re.I):
            return name
    return "Other video"


NEGATIVE_REASONS = {
    "creators": {"Dislike creator"},
    "media": {"Poor presentation"},
    "formats": {"Poor presentation", "Clickbait", "Repetitive", "Too theoretical"},
    "lengths": {"Too long"},
    "topics": {"Wrong topic"},
    "combinations": {"Wrong topic", "Poor presentation", "Too theoretical"},
}


def dislike_signal(dimension, feedback):
    reasons = set(json.loads(feedback))
    # A targeted complaint is evidence for that dimension only.
    if reasons.intersection(NEGATIVE) or reasons.intersection(REASONS["Other context"]):
        if reasons.isdisjoint(NEGATIVE_REASONS[dimension]):
            return "other_reason"
    return "dislike"


def length_bucket(duration):
    if not isinstance(duration, (int, float)) or duration <= 0:
        return None
    if duration < 600:
        return "Under 10 min"
    if duration < 1800:
        return "10–30 min"
    return "30–60 min" if duration < 3600 else "60+ min"


def analysis(db):
    db.create_function("content_format", 3, content_format, deterministic=True)
    db.create_function("length_bucket", 1, length_bucket, deterministic=True)
    db.create_function("dislike_signal", 2, dislike_signal, deterministic=True)
    db.create_function("normalize_phrase", 1, catalog.normalize_phrase, deterministic=True)
    reviewed = f"(favorite OR rating IS NOT NULL OR feedback!='[]') AND NOT {catalog.BLOCKED_VIDEO}"
    total = db.execute(f"SELECT count(*) FROM items WHERE {reviewed}").fetchone()[0]
    feedback = dict(
        db.execute(f"""SELECT value,count(*) AS n FROM items,json_each(feedback)
        WHERE feedback!='[]' AND NOT {catalog.BLOCKED_VIDEO}
        GROUP BY value ORDER BY n DESC,max(items.id) DESC,value""")
    )
    # Materialize only the fields used for counts. Never send descriptions,
    # whole metadata objects or unranked lists of tags and creators to Python.
    patterns = defaultdict(list)
    for row in db.execute(f"""
        WITH reviewed AS MATERIALIZED (
            SELECT id,rating,favorite,feedback,media_type,{catalog.channel_field("channel")} AS channel,
                {catalog.CHANNEL_IDENTITY} AS identity,
                content_format(media_type,coalesce(nullif(title,''),json_extract(corrections,'$.title'),
                    json_extract(metadata,'$.title'),''),
                    coalesce(json_extract(corrections,'$.live_status'),json_extract(metadata,'$.live_status'))) AS fmt,
                length_bucket({catalog.DURATION}) AS duration
            FROM items WHERE {reviewed}
        ), names AS (
            -- SQLite selects the channel from the unique row with the greatest id.
            SELECT identity,channel,max(id) FROM reviewed WHERE channel IS NOT NULL GROUP BY identity
        ), observations(dimension,feature,rating,favorite,feedback) AS (
            SELECT 'creators',identity,rating,favorite,feedback FROM reviewed WHERE identity!='name:'
            UNION ALL SELECT 'media',media_type,rating,favorite,feedback FROM reviewed
            UNION ALL SELECT 'formats',fmt,rating,favorite,feedback FROM reviewed
            UNION ALL SELECT 'lengths',duration,rating,favorite,feedback FROM reviewed WHERE duration IS NOT NULL
            UNION ALL SELECT 'topics',tag_key,rating,favorite,feedback FROM reviewed JOIN item_tags ON item_id=id
            UNION ALL SELECT 'combinations',tag_key||' · '||fmt,rating,favorite,feedback
                FROM reviewed JOIN item_tags ON item_id=id
        ), signals AS (
            SELECT dimension,feature,favorite,CASE WHEN rating='dislike' AND feedback!='[]'
                THEN dislike_signal(dimension,feedback) ELSE coalesce(rating,'unrated') END AS signal
            FROM observations WHERE rating IS NOT NULL OR favorite
        ), counts AS (
            SELECT dimension,feature,sum(favorite) favorites,sum(signal='like') AS likes,sum(signal='dislike') AS dislikes,
                sum(signal='neutral') AS neutral,sum(signal='other_reason') AS other_reason
            FROM signals GROUP BY dimension,feature
        ), labels AS (
            SELECT counts.*,CASE WHEN dimension='creators' THEN
                CASE WHEN channel IS NULL THEN substr(feature,4) ELSE normalize_phrase(channel) END
                ELSE feature END AS label
            FROM counts LEFT JOIN names ON dimension='creators' AND identity=feature
        ), ranked AS (
            SELECT *,row_number() OVER (PARTITION BY dimension
                ORDER BY favorites DESC,abs(likes-dislikes) DESC,likes DESC,label,feature) AS rank
            FROM labels
        ) SELECT dimension,feature,label,favorites,likes,dislikes,neutral,other_reason
            FROM ranked WHERE rank<=15 ORDER BY dimension,rank"""):
        entry = dict(row)
        dimension = entry.pop("dimension")
        feature = entry.pop("feature")
        if dimension == "creators":
            entry["creator"] = feature
        patterns[dimension].append(entry)
    return dict(
        reviewed=total,
        patterns=dict(patterns),
        feedback=feedback,
        controls=controls(db).model_dump(),
    )


def evaluate(db):
    results = {}
    for key, field in (("mode", "s.mode"), ("assistant", "i.agent"), ("strategy", "e.strategy")):
        results[key] = [
            dict(r)
            for r in db.execute(f"""SELECT {field} label,count(*) picks,count(rating) rated,
          count(*) FILTER(WHERE rating='like') liked,CASE WHEN count(rating)>=3 THEN
          round(100.0*count(*) FILTER(WHERE rating='like')/count(rating),1) END percent
          FROM items i LEFT JOIN recommendation_sessions s ON i.session_id=s.id
          LEFT JOIN evidence e ON e.item_id=i.id
          WHERE i.source='agent' AND nullif({field},'') IS NOT NULL GROUP BY {field}
          ORDER BY rated DESC,label LIMIT 30""")
        ]
    return results


def path_stage(title, feedback):
    reasons = json.loads(feedback)
    if (
        re.search(r"\b(advanced|expert|deep dive|masterclass)\b", title, re.I)
        or "Too advanced" in reasons
    ):
        return 2
    if (
        re.search(
            r"\b(beginner[s]?|intro(?:duction)?|basics|101|fundamentals|getting started)\b",
            title,
            re.I,
        )
        or "Too basic" in reasons
    ):
        return 0
    return 1


def learning_path(library, db, topic):
    policy = [rule for rule in catalog.rules(db) if rule["preference"] == "exclude"]

    def eligible(video, url, title, reason, meta, credits, tags, groups, match_topics):
        return not catalog.saved_exclusion(
            policy,
            video,
            title,
            reason,
            json.loads(meta),
            json.loads(credits),
            json.loads(tags),
            json.loads(groups),
            site=catalog.source_site(video, url),
            match_topics=json.loads(match_topics),
        )

    db.create_function("path_stage", 2, path_stage, deterministic=True)
    db.create_function("path_eligible", 9, eligible, deterministic=True)
    # Rank eligible rows once. A rare or absent stage must not force repeated
    # searches or full hydration of every matching item.
    matches = db.execute(
        f"""WITH candidates AS MATERIALIZED (
            SELECT id,favorite, status IN ('pending','in_progress') AS pending, coalesce(rating='like',0) AS liked,
                path_stage(coalesce(nullif(title,''),
                    nullif(json_extract(json_patch(metadata,corrections),'$.title'),''),url,''),feedback) AS stage
            FROM items WHERE status!='dismissed' AND metadata_status!='unavailable'
              AND coalesce(rating,'')!='dislike'
              AND (instr(fold(title||' '||coalesce(json_extract(json_patch(metadata,corrections),'$.title'),'')),:term)
                OR EXISTS(SELECT 1 FROM item_tags WHERE item_id=items.id AND instr(tag_key,:term)))
              AND (:unrestricted OR path_eligible(youtube_id,url,title,reason,json_patch(metadata,corrections),
                   json_array(channel_hint,channel_id_hint,{catalog.WORK_CREDIT}),
                   (SELECT json_group_array(name) FROM item_tags WHERE item_id=items.id),
                   (SELECT json_group_array(name) FROM memberships JOIN topics ON topics.id=group_id
                    WHERE item_id=items.id), {catalog.SCREEN_TOPICS_SQL}))
        ), ranked AS (
            SELECT id,stage,row_number() OVER (
                PARTITION BY stage ORDER BY pending DESC,favorite DESC,liked DESC,id DESC
            ) AS position FROM candidates
        ) SELECT id,stage FROM ranked WHERE position<=5 ORDER BY stage,position""",
        {"term": topic.casefold(), "unrestricted": not policy},
    ).fetchall()
    if not matches:
        return []
    ids = [key for key, _ in matches]
    rows = {r["id"]: r for r in library.items(ids=ids, full=False)}
    return [
        dict(
            id=key,
            media_type=rows[key]["media_type"],
            title=rows[key]["title"] or rows[key]["metadata"].get("title") or rows[key]["url"],
            url=rows[key]["url"],
            stage=["Introductory", "Practice", "Advanced"][level],
            status=rows[key]["status"],
        )
        for key, level in matches
    ]


def routes(app, library):
    @app.get("/discovery")
    def dashboard():
        with library.transaction(write=False) as db:
            return dict(
                analysis=analysis(db),
                evaluation=evaluate(db),
                index=semantics.status(db),
                revision=db.execute("SELECT revision FROM discovery").fetchone()[0],
            )

    @app.put("/discovery")
    def save(body: Controls, revision: int = Query(ge=0)):
        with library.transaction() as db:
            if not db.execute(
                "UPDATE discovery SET controls=?,revision=revision+1 WHERE revision=?",
                (body.model_dump_json(), revision),
            ).rowcount:
                raise ValueError("Controls changed. Refresh before saving.")

    @app.get("/path")
    def path(topic: str = Query(min_length=1, max_length=100)):
        with library.transaction(write=False) as db:
            return learning_path(library, db, topic.strip()) if topic.strip() else []

    @app.post("/similarity")
    def build():
        return semantics.build(library)

    @app.delete("/similarity")
    def clear():
        with library.transaction() as db:
            semantics.clear(db)

    @app.get("/similarity/{item}")
    def similar(item: int):
        with library.transaction(write=False) as db:
            return semantics.find(library, db, item, 10)
