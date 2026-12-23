"""Recommendation outcomes for the owner panel and read-only MCP reports."""

from typing import Literal

from pydantic import BaseModel, Field

from catalog import CHANNEL_IDENTITY, Filters, GroupScope, channel_field, criteria
from library import group_scope, tag_name


class Report(BaseModel):
    group_id: GroupScope = None
    channel: str | None = None
    tag: str | None = Field(default=None, max_length=60)
    days: int | None = Field(default=None, ge=1, le=3650)
    breakdown: Literal["channel", "tag", "month", "media"] = "channel"
    limit: int = Field(default=10, ge=1, le=30)


COUNTS = """count(*) AS picks, count(rating) AS rated, count(*) FILTER(WHERE favorite) AS favorites,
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


def report_scope(db, report, *, dated="created"):
    tests, args = criteria(Filters(channel=report.channel), None)
    scope, values = group_scope(report.group_id)
    tests.extend(scope)
    args.extend(values)
    if report.tag is not None:
        tests.append("id IN (SELECT item_id FROM item_tags WHERE tag_key=?)")
        args.append(tag_name(report.tag).casefold())
    if report.days is not None:
        # Creation times are UTC. Finished dates are days on the owner's calendar.
        now = "datetime('now',?)" if dated == "created" else "date('now','localtime',?)"
        tests.append(f"{dated} >= ?")
        args.append(db.execute(f"SELECT {now}", (f"-{report.days} days",)).fetchone()[0])
    return tests, args


class LibraryReport(BaseModel):
    group_id: GroupScope = None
    days: int | None = Field(default=None, ge=1, le=3650)


def library_stats(db, params):
    """Count every saved item. Recommendation outcomes stay in their own report."""
    tests, args = report_scope(db, Report(**params.model_dump()))
    where = " WHERE " + " AND ".join(tests) if tests else ""
    # A finished work can be older than the period, so this list has its own dates.
    done, done_args = report_scope(db, Report(**params.model_dump()), dated="finished")
    finished = [
        dict(row)
        for row in db.execute(
            f"""SELECT substr(finished,1,7) AS bucket, substr(finished,1,7) AS label,
            count(*) AS items FROM items WHERE {" AND ".join(["finished IS NOT NULL", *done])}
            GROUP BY bucket ORDER BY bucket DESC LIMIT 12""",
            done_args,
        )
    ]
    totals = db.execute(
        f"""SELECT count(*) AS items, count(*) FILTER(WHERE source='owner') AS added_by_owner,
            count(*) FILTER(WHERE rating='like') AS liked,
            count(*) FILTER(WHERE rating='neutral') AS neutral,
            count(*) FILTER(WHERE rating='dislike') AS disliked,
            count(*) FILTER(WHERE rating IS NULL) AS unrated,
            count(*) FILTER(WHERE favorite) AS favorites,
            count(*) FILTER(WHERE status='pending') AS pending,
            count(*) FILTER(WHERE status='in_progress') AS in_progress,
            count(*) FILTER(WHERE status='watched') AS completed,
            count(*) FILTER(WHERE status='dismissed') AS dismissed FROM items{where}""",
        args,
    ).fetchone()

    def ranked(key, label, *, source="items", having="", order="items DESC,bucket", limit=10):
        return [
            dict(row)
            for row in db.execute(
                f"""SELECT {key} AS bucket, {label} AS label, count(*) AS items,
                count(*) FILTER(WHERE rating='like') AS liked FROM {source}{where}
                GROUP BY bucket {having} ORDER BY {order} LIMIT ?""",
                [*args, limit],
            )
        ]

    liked = dict(having="HAVING liked>0 AND bucket!='name:'", order="liked DESC,items DESC,bucket")
    name = channel_field("channel")
    return {
        "totals": dict(totals),
        "media": ranked("media_type", "media_type", limit=20),
        "months": ranked(
            "substr(created,1,7)", "substr(created,1,7)", order="bucket DESC", limit=12
        ),
        "finished": finished,
        "creators": ranked(
            CHANNEL_IDENTITY, f"coalesce(min({name}),min({channel_field('channel_id')}))", **liked
        ),
        "tags": ranked(
            "tag_key",
            "min(name)",
            source="items JOIN item_tags ON items.id=item_tags.item_id",
            **liked,
        ),
    }


def recommendation_stats(db, report):
    tests, args = report_scope(db, report)
    tests.append("items.source='agent'")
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
        key = CHANNEL_IDENTITY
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
