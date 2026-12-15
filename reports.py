"""Shared, bounded library reports. No external requests."""

from difflib import SequenceMatcher

from fastapi import HTTPException, Query

from browse import HEALTH, Browse, conditions
from catalog import BLOCKED_VIDEO, CHANNEL_IDENTITY, channel_field, compact
from media import MediaFilter
from organizer import rows

NAME = channel_field("channel")
KEY = CHANNEL_IDENTITY
LABEL = "coalesce(nullif(title,''),json_extract(json_patch(metadata,corrections),'$.title'),url,youtube_id)"


def summary(db):
    return dict(
        db.execute("""SELECT count(*) total,count(*) FILTER(WHERE favorite) favorites,count(*) FILTER(WHERE kind='video') videos,
      count(*) FILTER(WHERE kind='page') pages,count(*) FILTER(WHERE metadata!='{}') with_metadata,
      count(*) FILTER(WHERE has_transcript(transcript)) with_captions,
      count(*) FILTER(WHERE NOT EXISTS(SELECT 1 FROM memberships WHERE item_id=items.id)) ungrouped,
      (SELECT count(*) FROM topics) groups,(SELECT count(DISTINCT tag_key) FROM item_tags) tags FROM items""").fetchone()
    ) | {
        "media_types": dict(
            db.execute("SELECT media_type,count(*) FROM items GROUP BY media_type")
        ),
        "ratings": dict(
            db.execute("SELECT coalesce(rating,'unrated'),count(*) FROM items GROUP BY rating")
        ),
        "metadata": dict(
            db.execute("SELECT metadata_status,count(*) FROM items GROUP BY metadata_status")
        ),
    }


def health(db, *, media_type: MediaFilter | None = None):
    counts = {}
    for key in HEALTH:
        clause, args = conditions(Browse(health=key, media_type=media_type))
        counts[key] = db.execute("SELECT count(*) FROM items" + clause, args).fetchone()[0]
    return counts


def page(library, db, before, limit, filters):
    # Descending keyset. Additions cannot shift the next page.
    clause, args = conditions(
        Browse.model_validate(filters.model_dump() if filters else {}), exact_channel=True
    )
    if before is not None:
        clause += (" AND " if clause else " WHERE ") + "id<?"
        args.append(before)
    ids = [
        r[0]
        for r in db.execute(
            "SELECT id FROM items" + clause + " ORDER BY id DESC LIMIT ?", [*args, limit + 1]
        )
    ]
    return {
        "items": [compact(r) for r in library.items(ids=ids[:limit], full=False)] if ids else [],
        "next_before": ids[limit - 1] if len(ids) > limit else None,
    }


def channels(db, query="", offset=0, limit=30, *, exact=False):
    if exact:
        match = f"max(channel_key({NAME})=channel_key(?)) OR {KEY}='id:'||?"
        args = (query.strip(), query.strip())
    else:
        # Match any recorded name in the group without filtering links out of its totals.
        match = f"max(instr(fold({NAME}),?)) OR instr(fold({KEY}),?)"
        args = (query.casefold(), query.casefold())
    return rows(
        db,
        f"""SELECT {KEY} AS creator,coalesce(min({NAME}),{KEY}) AS name,
        count(*) links,count(rating) rated,count(*) FILTER(WHERE rating='like') liked,
        count(*) FILTER(WHERE source='agent') recommended
        FROM items WHERE {KEY}!='name:'
        GROUP BY {KEY} HAVING {match}
        ORDER BY links DESC, creator LIMIT ? OFFSET ?""",
        (*args, limit, offset),
    )


def profile(db, creator):
    # Accept the stable key returned by channels or an exact name/ID.
    if not creator.strip():
        raise ValueError("Choose a creator.")
    if not creator.startswith(("id:", "name:")):
        matches = channels(db, creator, limit=100, exact=True)
        if len(matches) != 1:
            return {"matches": matches, "hint": "Use the exact creator key."}
        creator = matches[0]["creator"]
    return {
        "creator": creator,
        "media_types": dict(
            db.execute(
                f"SELECT media_type,count(*) FROM items WHERE {KEY}=? GROUP BY media_type",
                (creator,),
            )
        ),
        "ratings": dict(
            db.execute(
                f"SELECT coalesce(rating,'unrated'),count(*) FROM items WHERE {KEY}=? GROUP BY rating",
                (creator,),
            )
        ),
        "history": rows(
            db,
            f"""SELECT id,{LABEL} title,media_type,rating,status,source,agent,session_id,created FROM items WHERE {KEY}=? AND NOT {BLOCKED_VIDEO} ORDER BY id DESC LIMIT 30""",
            (creator,),
        ),
    }


def tags(db, query="", offset=0, rare=False):
    result = rows(
        db,
        """SELECT tag_key,min(name) name,count(*) uses FROM item_tags
       WHERE instr(tag_key,?) GROUP BY tag_key ORDER BY uses """
        + ("ASC" if rare else "DESC")
        + ",tag_key LIMIT 40 OFFSET ?",
        (query.casefold(), offset),
    )
    for row in result:
        key = row.pop("tag_key")
        options = db.execute(
            """SELECT tag_key,min(name) FROM item_tags WHERE tag_key!=? AND
         substr(tag_key,1,1)=? AND abs(length(tag_key)-?)<=3 GROUP BY tag_key ORDER BY tag_key LIMIT 200""",
            (key, key[:1], len(key)),
        )
        row["similar"] = [
            name for k, name in options if SequenceMatcher(None, k, key).ratio() >= 0.8
        ][:4]
    return result


def proposals(db, before, limit):
    # Use existing assignments as evidence. No mutations or speculative new labels.
    examples = rows(
        db,
        f"""SELECT id,{LABEL} title FROM items WHERE id<? AND NOT {BLOCKED_VIDEO} AND
        (NOT EXISTS(SELECT 1 FROM memberships WHERE item_id=items.id)
        OR NOT EXISTS(SELECT 1 FROM item_tags WHERE item_id=items.id))
        ORDER BY id DESC LIMIT ?""",
        (before or 2**63 - 1, limit + 1),
    )
    for row in examples[:limit]:
        key = row["id"]
        row["groups"] = rows(
            db,
            f"""SELECT t.id,t.name,count(DISTINCT b.item_id) examples FROM item_tags a
          JOIN item_tags b ON a.tag_key=b.tag_key JOIN memberships m ON m.item_id=b.item_id
          JOIN topics t ON m.group_id=t.id JOIN items ON items.id=b.item_id
          WHERE a.item_id=? AND NOT {BLOCKED_VIDEO} AND NOT EXISTS
          (SELECT 1 FROM memberships WHERE item_id=? AND group_id=t.id)
          GROUP BY t.id ORDER BY examples DESC,t.id LIMIT 3""",
            (key, key),
        )
        row["tags"] = rows(
            db,
            f"""SELECT min(name) name,count(*) examples FROM items JOIN item_tags x ON items.id=x.item_id
            WHERE NOT {BLOCKED_VIDEO} AND {KEY}=(SELECT {KEY} FROM items WHERE id=?) AND {KEY}!='name:'
            AND NOT EXISTS(SELECT 1 FROM item_tags WHERE item_id=? AND tag_key=x.tag_key)
            GROUP BY x.tag_key ORDER BY examples DESC,x.tag_key LIMIT 5""",
            (key, key),
        )
    return {
        "proposals": examples[:limit],
        "next_before": examples[limit - 1]["id"] if len(examples) > limit else None,
    }


def excerpt(db, item_id, query, offset, length):
    text = db.execute("SELECT transcript FROM items WHERE id=?", (item_id,)).fetchone()
    if not text:
        raise ValueError("Unknown item.")
    text = text[0] or ""
    if query.strip():
        import re

        match = re.compile(re.escape(query.strip()), re.I).search(text, offset)
        if not match:
            return {"text": "", "next_offset": None}
        offset = max(offset, match.start() - length // 4)
    end = offset + length
    return {
        "text": text[offset:end],
        "offset": offset,
        "next_offset": end if end < len(text) else None,
    }


def routes(app, library):
    @app.get("/organize")
    def report(
        kind: str,
        q: str = "",
        offset: int = Query(0, ge=0, le=10000000),
        rare: bool = False,
        media_type: MediaFilter | None = None,
    ):
        # Free-text searches are bounded separately from exact keys returned by channels().
        if kind != "creator" and len(q) > 250:
            raise HTTPException(422, "Search at most 250 characters.")
        with library.transaction(write=False) as db:
            if kind == "tags":
                return tags(db, q, offset, rare)
            if kind == "channels":
                return channels(db, q, offset)
            if kind == "creator":
                return profile(db, q)
            return {"summary": summary(db), "health": health(db, media_type=media_type)}
