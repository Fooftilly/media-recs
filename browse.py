"""Bounded owner queries. IDs, counts and hydrated rows share a read snapshot."""

import json
from typing import Literal

from pydantic import Field, model_validator

import access
import metadata
import organizer
import semantics
from catalog import (
    AUTOMATIC_METADATA,
    BLOCKED_VIDEO,
    DURATION,
    SEPARATOR,
    WORK_DATE,
    Filters,
    channel_field,
    criteria,
    rules,
)
from library import WATCH_PREFIX, group_scope, tag_name
from taste import MEDIA_REASONS, REASONS, profile_state

META = "json_patch(metadata,corrections)"
CHANNEL = f"coalesce({channel_field('channel')},'')"
ORDER = {
    "Newest": "created DESC,id DESC",
    "Oldest": "created,id",
    "Channel": f"fold({CHANNEL}),id DESC",
    # Date-only values mean midnight UTC. Unparseable or missing dates sort last.
    "Published": f"""julianday(CASE WHEN {WORK_DATE} IS NOT NULL
        THEN substr({WORK_DATE}||'-01-01',1,10)
        ELSE json_extract({META},'$.published') END) DESC,id DESC""",
    "Rating": "CASE rating WHEN 'like' THEN 1 WHEN 'neutral' THEN 2 WHEN 'dislike' THEN 3 ELSE 4 END,id DESC",
    "Shortest": f"nullif({DURATION},0) ASC NULLS LAST,id DESC",
    "Longest": f"nullif({DURATION},0) DESC NULLS LAST,id DESC",
    "Finished": "finished DESC NULLS LAST,id DESC",
    # The seed keeps one order across pages. A new seed reshuffles.
    "Random": "shuffle({seed},id),id",
    "Title": f"fold(coalesce(nullif(title,''),nullif(json_extract({META},'$.title'),''),url,'{WATCH_PREFIX}'||youtube_id)),id DESC",
}


SavedView = Literal["next", "queue", "revisit", "library"]


class Browse(Filters):
    page: int = Field(default=1, ge=1)
    size: int = Field(default=25, ge=1, le=100)
    span: int = Field(default=1, ge=1, le=3)
    sort: Literal[
        "Newest",
        "Oldest",
        "Title",
        "Published",
        "Channel",
        "Rating",
        "Shortest",
        "Longest",
        "Finished",
        "Random",
    ] = "Newest"
    seed: int = Field(default=0, ge=0, lt=2**31)
    source: Literal["agent", "owner"] | None = None
    metadata_status: Literal["ready", "failed", "queued", "unavailable", "manual"] | None = None
    continue_view: SavedView | None = None
    later: bool = False
    blocked: bool = False
    health: Literal["untagged", "missing", "duplicates", "unavailable"] | None = None
    # Exact creator keys include a prefix and may expand during Unicode case folding.
    creator: str | None = None
    query: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def bounded_window(self):
        if self.continue_view and (self.blocked or self.later):
            raise ValueError("Choose Continue or a separate library shortcut.")
        if self.size * self.span > 100:
            raise ValueError("Request at most 100 items at a time.")
        return self


TITLE = f"fold(trim(coalesce(nullif(title,''),json_extract({META},'$.title'),'')))"
HEALTH = {
    "untagged": "NOT EXISTS(SELECT 1 FROM item_tags WHERE item_id=items.id)",
    "missing": "kind!='work' AND metadata='{}'",
    "duplicates": f"{TITLE} IN (SELECT {TITLE} FROM items WHERE {TITLE}!='' GROUP BY {TITLE} HAVING count(*)>1)",
    "unavailable": "metadata_status='unavailable'",
}


# Search every owner-visible field except saved captions, which have their own filter.
# A separator keeps a literal phrase inside one field.
SEARCHED = f" || '{SEPARATOR}' || ".join(
    [
        "title",
        "reason",
        "creator",
        "media_type",
        "coalesce(release_year,'')",
        "user_comment",
        f"coalesce(url,'{WATCH_PREFIX}'||youtube_id,'')",
        f"coalesce({CHANNEL},'')",
        *(
            f"coalesce((SELECT group_concat({value},'{SEPARATOR}') FROM {source}),'')"
            for value, source in (
                ("value", "json_each(screen)"),
                ("atom", "json_tree(identity) WHERE type='text'"),
                ("value", "json_each(feedback)"),
                ("tag_key", "item_tags WHERE item_id=items.id"),
                (
                    "value",
                    f"json_each({META}) WHERE key IN ('title','author','description')",
                ),
                ("value", f"json_each({META},'$.tags')"),
            )
        ),
    ]
)


def conditions(params, *, exact_channel=False, owner=False):
    tests, args = group_scope(params.group_id)
    tests.append(BLOCKED_VIDEO if params.blocked else "NOT " + BLOCKED_VIDEO)
    extra, values = criteria(
        params if exact_channel else params.model_copy(update={"channel": None}), None
    )
    tests.extend(extra)
    args.extend(values)
    for key in ("source", "metadata_status"):
        if value := getattr(params, key):
            tests.append(key + "=?")
            args.append(value)
    if owner and params.rating == "unrated" and not params.status:
        # Dismissing a pick is an answer. An explicit status filter still finds it.
        tests.append("status!='dismissed'")
    queued = "id IN (SELECT item_id FROM watch_later)"
    if params.later or params.continue_view == "queue":
        tests.append(queued)
    elif params.continue_view == "next":
        tests.append(f"(status='in_progress' OR (status='pending' AND {queued}))")
    elif params.continue_view == "revisit":
        tests.append("status='pending'")
    if params.health:
        tests.append(HEALTH[params.health])
    if params.creator:
        from catalog import CHANNEL_IDENTITY

        tests.append(f"{CHANNEL_IDENTITY}=?")
        args.append(params.creator)
    if params.tag:
        tests.append("id IN (SELECT item_id FROM item_tags WHERE tag_key=?)")
        args.append(tag_name(params.tag).casefold())
    if params.channel and not exact_channel:
        tests.append(f"instr(fold({CHANNEL}),?)")
        args.append(params.channel.casefold())
    if text := params.query.strip():
        tests.append(f"matches_search({SEARCHED},?)")
        args.append(text)
    return where(tests), args


def where(tests):
    return " WHERE " + " AND ".join(tests) if tests else ""


def queue(db):
    state = dict(
        db.execute("SELECT active,metadata_version,overview_version FROM runtime").fetchone()
    )
    state["index_pending"] = bool(
        db.execute("SELECT maintenance IN ('stale','building','error') FROM discovery").fetchone()[
            0
        ]
    )
    state["queue"] = dict(
        db.execute("SELECT metadata_status,count(*) FROM items GROUP BY metadata_status")
    )
    state["manual"] = db.execute("SELECT count(*) FROM items WHERE next_refresh=-1").fetchone()[0]
    state["due"] = db.execute(
        f"""SELECT count(*) FROM items WHERE kind!='work' AND next_refresh<=unixepoch()
        AND ({AUTOMATIC_METADATA} OR next_refresh=-1)"""
    ).fetchone()[0]
    state["paused"] = metadata.pauses(db)
    state["settings"] = dict(
        db.execute("SELECT automatic,days,retry_hours FROM settings").fetchone()
    )
    return state


def dashboard(db, group_id, blocked, media_type):
    tests, args = group_scope(group_id)
    tests.append(BLOCKED_VIDEO if blocked else "NOT " + BLOCKED_VIDEO)
    media_tests, media_args = criteria(Filters(media_type=media_type), None)
    tests.extend(media_tests)
    args.extend(media_args)
    counts = {"pending": 0, "like": 0, "neutral": 0, "dislike": 0, "dismissed": 0}
    counts.update(
        db.execute(
            "SELECT coalesce(rating,iif(status='dismissed','dismissed','pending')),count(*) FROM items"
            + where(tests)
            + " GROUP BY 1",
            args,
        )
    )
    counts["all"] = sum(counts.values())
    # Unrated leaves dismissed items out, but the whole library includes them.
    del counts["dismissed"]
    stats = dict(
        db.execute("""SELECT count(*) total,count(rating) rated,count(*) FILTER(WHERE favorite) favorites,
            count(*) FILTER(WHERE source='agent') recommended,
            count(*) FILTER(WHERE source='agent' AND rating='like') accepted,
            count(*) FILTER(WHERE status='in_progress') in_progress,
            count(*) FILTER(WHERE status='watched') watched,
            count(*) FILTER(WHERE status='dismissed') dismissed FROM items""").fetchone()
    )
    return dict(
        **organizer.overview(db, media_type),
        scope=group_id,
        blocked_scope=blocked,
        media_scope=media_type,
        counts=counts,
        stats=stats,
        taste=profile_state(db),
        feedback_options=REASONS,
        media_feedback=MEDIA_REASONS,
        rules=rules(db),
        media=dict(db.execute("SELECT media_type,count(*) FROM items GROUP BY media_type")),
        groups=[dict(r) for r in db.execute("SELECT * FROM topics ORDER BY name")],
        tags=[r[0] for r in db.execute("SELECT min(name) FROM item_tags GROUP BY tag_key")],
        agents=access.list_keys(db),
        companions=access.list_keys(db, kind="youtube"),
        captures=access.list_keys(db, kind="capture"),
        browsers=access.list_browsers(db),
        history=[dict(r) for r in db.execute("SELECT * FROM history ORDER BY id DESC LIMIT 100")],
    )


def item_window(library, db, params, *, owner):
    """Read one ordered snapshot. Only the UI moves back from a deleted last page."""
    clause, args = conditions(params, owner=owner)
    if params.query.strip():
        # Scan the text once. Counting and paging then use the matching IDs.
        found = [row[0] for row in db.execute("SELECT id FROM items" + clause, args)]
        clause, args = " WHERE id IN (SELECT value FROM json_each(?))", [json.dumps(found)]
    total = db.execute("SELECT count(*) FROM items" + clause, args).fetchone()[0]
    page = params.page
    if owner:
        pages = (total + params.size - 1) // params.size
        page = min(page, max(1, pages - params.span + 1))
    position = "(SELECT position FROM watch_later WHERE item_id=items.id)"
    order = ORDER[params.sort]
    if params.sort == "Random":
        order = order.format(seed=params.seed)
    if params.later or params.continue_view == "queue":
        order = f"{position},id"
    elif params.continue_view == "next":
        order = f"{position} ASC NULLS LAST,created DESC,id DESC"
    elif params.continue_view == "revisit":
        order = ORDER["Oldest"]
    ids = [
        r[0]
        for r in db.execute(
            f"SELECT id FROM items{clause} ORDER BY {order} LIMIT ? OFFSET ?",
            [*args, params.size * params.span, (page - 1) * params.size],
        )
    ]
    items = library.items(ids=ids, full=False, include_defaults=owner) if ids else []
    rows = {item["id"]: item for item in items}
    if ids and params.continue_view:
        for item, rank, seconds, duration in db.execute(
            f"""SELECT id,{position},(SELECT seconds FROM playback WHERE item_id=items.id),
                {DURATION} FROM items WHERE id IN (SELECT value FROM json_each(?))""",
            (json.dumps(ids),),
        ):
            rows[item].update(
                queue_position=rank, playback_seconds=seconds, duration_seconds=duration
            )
    return rows, ids, page, total


def hidden(library, params, ids):
    """Return the given items that no page of this view would show."""
    with library.transaction(write=False) as db:
        clause, args = conditions(params, owner=True)
        rows = db.execute(
            f"""SELECT id FROM items WHERE id NOT IN (SELECT id FROM items{clause})
            AND id IN (SELECT value FROM json_each(?)) ORDER BY id""",
            (*args, json.dumps(ids)),
        )
        return [row[0] for row in rows]


def browse(library, params, *, overview):
    with library.transaction(write=False) as db:
        rows, ids, page, total = item_window(library, db, params, owner=True)
        scope, scope_args = organizer.queue_scope(params.media_type)
        for row in db.execute(
            f"""SELECT w.item_id,
               EXISTS(SELECT 1 FROM watch_later JOIN items ON items.id=item_id WHERE position<w.position AND {scope}) AS has_previous,
               EXISTS(SELECT 1 FROM watch_later JOIN items ON items.id=item_id WHERE position>w.position AND {scope}) AS has_next
               FROM watch_later w WHERE item_id IN (SELECT value FROM json_each(?))""",
            (*scope_args, *scope_args, json.dumps(ids)),
        ):
            rows[row[0]].update(later=True, later_previous=bool(row[1]), later_next=bool(row[2]))
        result = dict(items=[rows[i] for i in ids], page=page, total=total, **queue(db))
        result["similarity"] = semantics.readiness(db) == "ready"
        if overview:
            result.update(dashboard(db, params.group_id, params.blocked, params.media_type))
        return result
