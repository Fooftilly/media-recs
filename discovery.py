"""Recommendation controls, evidence and feedback patterns. No network access."""

import json
import re
from collections import Counter, defaultdict

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field

import catalog
import semantics
from taste import REASONS, profile_state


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
        likes TEXT, preferences TEXT, strategy TEXT)""")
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

    def consider(self, v, tags):
        c = self.config
        channels = {catalog.rule_key("channel", key) for key in (v.channel_id, v.channel) if key}
        topics = {tag.casefold() for tag in tags}
        if (c.channel_limit or c.channel_days) and not channels:
            return "Supply a channel for diversity checks"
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
              AND (channel_key({catalog.channel_field("channel")}) IN names OR
                   channel_key({catalog.channel_field("channel_id")}) IN names) LIMIT 1""",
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
                "SELECT count(*) FROM items WHERE rating='like' AND id IN (SELECT value FROM json_each(?))",
                (json.dumps(sorted(ids)),),
            ).fetchone()[0] != len(ids):
                return "Reference only liked library items"
        if v.preferences_used:
            profile = profile_state(self.db)["profile"]
            if any(not profile.get(k) or profile[k] == "any" for k in v.preferences_used):
                return "Reference only populated taste fields"
        self.channels.update(channels)
        self.topics.update(topics)


def record(db, item, v, strategy):
    db.execute(
        "INSERT INTO evidence VALUES(?,?,?,?)",
        (
            item,
            json.dumps(list(dict.fromkeys(v.inspired_by))),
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
        by_id[item]["evidence"] = dict(preferences=json.loads(prefs), likes=[], strategy=strategy)
    for item, ref, title in db.execute(
        """SELECT item_id,items.id,coalesce(nullif(title,''),json_extract(json_patch(metadata,corrections),'$.title'),url,youtube_id)
        FROM evidence JOIN json_each(likes) refs JOIN items ON items.id=refs.value
        WHERE item_id IN (SELECT value FROM json_each(?)) ORDER BY item_id,refs.key""",
        args,
    ):
        by_id[item]["evidence"]["likes"].append(dict(id=ref, title=title))


def content_format(kind, title, meta):
    if kind == "page":
        return "Article"
    if meta.get("live_status") in {"is_live", "post_live", "was_live"}:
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


def analysis(db):
    buckets = defaultdict(lambda: defaultdict(Counter))
    feedback = Counter()
    creators = {}
    total = 0
    for (
        rating,
        raw,
        kind,
        title,
        channel,
        identity,
        meta,
        tags,
    ) in db.execute(f"""SELECT rating,feedback,kind,title,{catalog.channel_field("channel")},{catalog.CHANNEL_IDENTITY},
      json_patch(metadata,corrections),(SELECT json_group_array(tag_key) FROM item_tags WHERE item_id=items.id)
      FROM items WHERE rating IS NOT NULL OR feedback!='[]' ORDER BY id DESC"""):
        total += 1
        meta = json.loads(meta)
        reasons = json.loads(raw)
        feedback.update(reasons)
        complaints = set(REASONS["What missed"]).intersection(reasons)
        context = set(REASONS["Other context"]).intersection(reasons)
        fmt = content_format(kind, title or meta.get("title") or "", meta)
        duration = meta.get("duration_seconds")
        length = None
        if isinstance(duration, (int, float)) and duration > 0:
            length = (
                "Under 10 min"
                if duration < 600
                else "10–30 min"
                if duration < 1800
                else "30–60 min"
                if duration < 3600
                else "60+ min"
            )

        def observe(
            group, value, negative, rating=rating, complaints=complaints, context=context
        ):
            if value and rating:
                # A targeted complaint is evidence for that dimension only.
                signal = rating
                if (
                    rating == "dislike"
                    and (complaints or context)
                    and not negative.intersection(complaints)
                ):
                    signal = "other_reason"
                buckets[group][value][signal] += 1

        if identity != "name:":
            if channel:
                creators.setdefault(identity, catalog.normalize_phrase(channel))
            observe("creators", identity, {"Dislike creator"})
        observe("formats", fmt, {"Poor presentation", "Clickbait", "Repetitive", "Too theoretical"})
        observe("lengths", length, {"Too long"})
        for tag in json.loads(tags):
            observe("topics", tag, {"Wrong topic"})
            observe(
                "combinations",
                tag + " · " + fmt,
                {"Wrong topic", "Poor presentation", "Too theoretical"},
            )
    patterns = {}
    for group, values in buckets.items():
        ranked = [
            dict(
                label=creators.get(k, k[3:]) if group == "creators" else k,
                **({"creator": k} if group == "creators" else {}),
                likes=c["like"],
                dislikes=c["dislike"],
                neutral=c["neutral"],
                other_reason=c["other_reason"],
            )
            for k, c in values.items()
        ]
        patterns[group] = sorted(
            ranked, key=lambda r: (-abs(r["likes"] - r["dislikes"]), -r["likes"], r["label"])
        )[:15]
    return dict(
        reviewed=total,
        patterns=patterns,
        feedback=dict(feedback.most_common()),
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


def learning_path(library, db, topic):
    # Scan ordered candidates in bounded batches until every stage is full.
    # Eligibility and classification precede each stage's limit.
    stages = [[], [], []]
    cursor = (2, 2, 2**63 - 1)
    while not all(len(stage) == 5 for stage in stages):
        candidates = db.execute(
            """SELECT id,status='pending',coalesce(rating='like',0) FROM items
       WHERE kind='video' AND status!='dismissed'
       AND metadata_status!='unavailable' AND coalesce(rating,'')!='dislike' AND
       (instr(fold(title||' '||coalesce(json_extract(json_patch(metadata,corrections),'$.title'),'')),?)
       OR EXISTS(SELECT 1 FROM item_tags WHERE item_id=items.id AND instr(tag_key,?)))
       AND (status='pending',coalesce(rating='like',0),id)<(?,?,?)
       ORDER BY status='pending' DESC,coalesce(rating='like',0) DESC,id DESC LIMIT 100""",
            (topic.casefold(), topic.casefold(), *cursor),
        ).fetchall()
        if not candidates:
            break
        ids = [r[0] for r in candidates]
        last, pending, liked = candidates[-1]
        cursor = (pending, liked, last)
        hydrated = {r["id"]: r for r in library.items(ids=ids, full=False)}
        for key in ids:
            row = hydrated[key]
            if row["excluded"]:
                continue
            title = row["title"] or row["metadata"].get("title") or row["url"]
            level = (
                2
                if re.search(r"\b(advanced|expert|deep dive|masterclass)\b", title, re.I)
                or "Too advanced" in row["feedback"]
                else 0
                if re.search(
                    r"\b(beginner[s]?|intro(?:duction)?|basics|101|fundamentals|getting started)\b",
                    title,
                    re.I,
                )
                or "Too basic" in row["feedback"]
                else 1
            )
            if len(stages[level]) == 5:
                continue
            stages[level].append(
                dict(
                    title=title,
                    url=row["url"],
                    stage=["Introductory", "Practice", "Advanced"][level],
                    status=row["status"],
                )
            )
    return [item for stage in stages for item in stage]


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
