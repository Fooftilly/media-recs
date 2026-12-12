"""Recommendation outcomes for the owner panel and read-only MCP reports."""

from typing import Literal

from pydantic import BaseModel, Field

from catalog import Filters, GroupScope, channel_field, criteria
from library import group_scope, tag_name


class Report(BaseModel):
    group_id: GroupScope = None
    channel: str | None = Field(default=None, max_length=200)
    tag: str | None = Field(default=None, max_length=60)
    days: int | None = Field(default=None, ge=1, le=3650)
    breakdown: Literal["channel", "tag", "month", "media"] = "channel"
    limit: int = Field(default=10, ge=1, le=30)


COUNTS = """count(*) AS picks, count(rating) AS rated,
    count(*) FILTER(WHERE rating='like') AS liked,
    count(*) FILTER(WHERE rating='neutral') AS neutral,
    count(*) FILTER(WHERE rating='dislike') AS disliked,
    count(*) FILTER(WHERE status='watched') AS watched,
    count(*) FILTER(WHERE status='dismissed') AS dismissed,
    count(*) FILTER(WHERE status='pending' AND rating IS NULL) AS awaiting_rating,
    min(created) FILTER(WHERE status='pending' AND rating IS NULL) AS oldest_pending"""


def outcomes(row):
    result = dict(row)
    for key, numerator, denominator in [
        ("like_pct", "liked", "rated"),
        ("rating_pct", "rated", "picks"),
        ("dismissal_pct", "dismissed", "picks"),
        ("watch_pct", "watched", "picks"),
        ("acceptance_pct", "liked", "picks"),
    ]:
        n = row[denominator]
        result[key] = round(100 * row[numerator] / n, 1) if n else None
    return result


def recommendation_stats(db, report):
    tests, args = criteria(Filters(channel=report.channel), None)
    tests.append("items.source='agent'")
    scope, values = group_scope(report.group_id)
    tests.extend(scope)
    args.extend(values)
    if report.tag is not None:
        tests.append("id IN (SELECT item_id FROM item_tags WHERE tag_key=?)")
        args.append(tag_name(report.tag).casefold())
    if report.days is not None:
        tests.append("created >= ?")
        cutoff = db.execute("SELECT datetime('now', ?)", (f"-{report.days} days",)).fetchone()[0]
        args.append(cutoff)
    where = " WHERE " + " AND ".join(tests)
    totals = db.execute(f"SELECT {COUNTS} FROM items" + where, args).fetchone()
    source = "items"
    identity = ""
    order = "picks DESC, bucket"
    if report.breakdown == "tag":
        source = "items JOIN item_tags ON items.id=item_tags.item_id"
        key, label = "tag_key", "min(name)"
    elif report.breakdown == "media":
        key, label = "media_type", "media_type"
    elif report.breakdown == "month":
        key, label = "substr(created,1,7)", "substr(created,1,7)"
        order = "bucket DESC"
    else:
        name = channel_field("channel")
        channel_id = channel_field("channel_id")
        key = f"coalesce('id:'||{channel_id}, 'name:'||channel_key({name}))"
        label = f"coalesce(min({name}), min({channel_id}), 'Unknown channel')"
        identity = f"min({channel_id}) AS channel_id,"
    rows = db.execute(
        f"""SELECT {key} AS bucket, {label} AS label, {identity} {COUNTS} FROM {source}
            {where} GROUP BY bucket ORDER BY {order} LIMIT ?""",
        [*args, report.limit],
    )
    return {
        "totals": outcomes(totals),
        "breakdown": report.breakdown,
        "rows": [outcomes(row) for row in rows],
    }
