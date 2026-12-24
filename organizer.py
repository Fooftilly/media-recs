"""Owner-only saved views, queue ordering and transactional edit history."""

import json
from contextlib import contextmanager
from typing import Literal

from pydantic import BaseModel, Field

from catalog import BLOCKED_VIDEO, Filters, criteria
from media import MediaFilter


def install(db):
    db.execute("""CREATE TABLE saved_views(
      id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT COLLATE NOCASE UNIQUE,
      kind TEXT NOT NULL, spec TEXT NOT NULL)""")
    db.execute("""CREATE TABLE watch_later(
      item_id INTEGER PRIMARY KEY REFERENCES items ON DELETE CASCADE, position INTEGER NOT NULL)""")
    db.execute("CREATE INDEX later_order ON watch_later(position,item_id)")
    db.execute("""CREATE TABLE recycle(
      id INTEGER PRIMARY KEY AUTOINCREMENT,action TEXT,summary TEXT,data TEXT,
      created TEXT DEFAULT CURRENT_TIMESTAMP)""")
    for table in ("saved_views", "watch_later", "recycle"):
        for event in ("INSERT", "DELETE", "UPDATE"):
            db.execute(f"""CREATE TRIGGER overview_{table}_{event}
             AFTER {event} ON {table} BEGIN UPDATE runtime SET overview_version=overview_version+1; END""")


TAG_FIELDS = ("tag", "tags_all", "tags_any", "tags_none")


def queue_scope(media_type):
    tests, args = criteria(Filters(media_type=media_type), None)
    return " AND ".join([f"NOT {BLOCKED_VIDEO}", *tests]), args


def overview(db, media_type):
    scope, args = queue_scope(media_type)
    return dict(
        views=[
            dict(
                id=key,
                name=name,
                kind=kind,
                tag_rules={k: v for k, v in json.loads(spec).items() if k in TAG_FIELDS},
            )
            for key, name, kind, spec in db.execute(
                "SELECT id,name,kind,spec FROM saved_views ORDER BY name"
            )
        ],
        later=db.execute(
            f"SELECT count(*) FROM watch_later JOIN items ON items.id=item_id WHERE {scope}", args
        ).fetchone()[0],
    )


class Move(BaseModel):
    action: Literal["add", "remove", "before", "after", "up", "down"]
    target: int | None = None
    media_type: MediaFilter | None = None


def move(db, item, body):
    if body.action == "add":
        db.execute(
            "INSERT OR IGNORE INTO watch_later SELECT ?,coalesce(max(position),0)+1 FROM watch_later",
            (item,),
        )
        return
    if body.action == "remove":
        db.execute("DELETE FROM watch_later WHERE item_id=?", (item,))
        return
    if body.action in ("up", "down"):
        scope, args = queue_scope(body.media_type)
        row = db.execute(
            f"SELECT position FROM watch_later JOIN items ON items.id=item_id WHERE item_id=? AND {scope}",
            (item, *args),
        ).fetchone()
        if row is None:
            raise ValueError("This item is no longer in this queue.")
        order = "DESC" if body.action == "up" else "ASC"
        op = "<" if body.action == "up" else ">"
        neighbor = db.execute(
            f"SELECT item_id,position FROM watch_later JOIN items ON items.id=item_id WHERE position{op}? AND {scope} ORDER BY position {order} LIMIT 1",
            (row[0], *args),
        ).fetchone()
        if neighbor is not None:
            db.executemany(
                "UPDATE watch_later SET position=? WHERE item_id=?",
                [(neighbor[1], item), (row[0], neighbor[0])],
            )
        return
    places = dict(
        db.execute(
            "SELECT item_id,position FROM watch_later WHERE item_id IN (?,?)", (item, body.target)
        )
    )
    if len(places) != 2:
        raise ValueError("Choose two different queued items. Refresh if the queue changed.")
    old = places[item]
    new = places[body.target] + int(body.action == "after") - int(old < places[body.target])
    db.execute(
        "UPDATE watch_later SET position=position+? WHERE position BETWEEN ? AND ?",
        (1 if old > new else -1, min(old, new), max(old, new)),
    )
    db.execute("UPDATE watch_later SET position=? WHERE item_id=?", (new, item))


def rows(db, sql, args=()):
    return [dict(r) for r in db.execute(sql, args)]


def remember(db, action, summary, data):
    record = db.execute(
        "INSERT INTO recycle(action,summary,data) VALUES(?,?,?)",
        (action, summary, json.dumps(data)),
    )
    # Deleted items stay until the owner restores or purges them. Agent edits
    # cannot evict undo records for owner actions.
    if action not in ("delete", "agent delete", "merge"):
        db.execute(
            """DELETE FROM recycle WHERE id IN (SELECT id FROM recycle
            WHERE action NOT IN ('delete','agent delete','merge') AND (action='agent edit')=? ORDER BY id DESC LIMIT -1 OFFSET 50)""",
            (action == "agent edit",),
        )
    return record.lastrowid


def drop_group(db, group):
    topic = db.execute("SELECT * FROM topics WHERE id=?", (group,)).fetchone()
    if not topic:
        raise ValueError("Group no longer exists.")
    members = rows(db, "SELECT * FROM memberships WHERE group_id=?", (group,))
    remember(db, "delete group", topic["name"], dict(topics=[dict(topic)], memberships=members))
    db.execute("DELETE FROM topics WHERE id=?", (group,))


def capture(db, action, ids):
    args = (json.dumps(ids),)
    keys = " IN (SELECT value FROM json_each(?))"
    if action == "delete":
        data = {
            "items": rows(db, "SELECT * FROM items WHERE id" + keys, args),
            "recommendation_sessions": rows(
                db,
                "SELECT * FROM recommendation_sessions WHERE id IN (SELECT session_id FROM items WHERE id"
                + keys
                + ")",
                args,
            ),
        }
        for table in ("item_tags", "memberships", "watch_later", "evidence", "playback"):
            data[table] = rows(db, f"SELECT * FROM {table} WHERE item_id" + keys, args)
        return data
    if action in ("tag", "group"):
        table = "item_tags" if action == "tag" else "memberships"
        return rows(db, f"SELECT * FROM {table} WHERE item_id" + keys + " ORDER BY 1,2", args)
    fields = {
        "rate": "rating",
        "favorite": "favorite",
        "progress": "media_type,title,creator,release_year,url,youtube_id,status,progress,json_remove(identity,'$.sources') AS qualifier",
        "episodes": """media_type,status,json_extract(screen,'$.provider') provider,
            json_extract(screen,'$.tmdb_type') namespace,json_extract(screen,'$.source_id') source_id,
            coalesce(json_extract(screen,'$.watched_episodes'),'[]') watched""",
        "status": "status,finished",
        "finished": "status,finished",
        "refresh": "metadata_status,next_refresh,failure,last_attempt,refreshed_at",
    }[action]
    return rows(db, f"SELECT id,{fields} FROM items WHERE id" + keys + " ORDER BY id", args)


def renamed_views(db, old, name):
    from library import tag_name

    changes = {}
    for key, raw in db.execute("SELECT id,spec FROM saved_views"):
        spec = json.loads(raw)
        for field in TAG_FIELDS:
            value = spec.get(field)
            if not value:
                continue
            tags = [tag_name(t) for t in value.split(",") if t.strip()]
            if not any(t.casefold() == old for t in tags):
                continue
            renamed = {}
            for tag in tags:
                tag = name if tag.casefold() == old else tag
                renamed.setdefault(tag.casefold(), tag)
            spec[field] = ",".join(renamed.values())
        if spec != json.loads(raw):
            changes[key] = json.dumps(spec)
    return changes


def view_specs(db, ids):
    return rows(
        db,
        "SELECT id,spec FROM saved_views WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id",
        (json.dumps(list(ids)),),
    )


RELATIONS = {"tag": ("item_tags", "tag_key"), "group": ("memberships", "group_id")}


def keyed(action, records):
    _, field = RELATIONS[action]
    return {(r["item_id"], r[field]): r for r in records}


@contextmanager
def record_edit(db, action, ids, *, views=None, agent=None):
    ids = list(set(ids))
    before = capture(db, action, ids)
    views_before = view_specs(db, views or ())
    receipt = {}
    yield receipt
    summary = f"{len(ids)} links"
    if action == "delete":
        if len(ids) == 1:
            row = before["items"][0]
            summary = row["title"] or row["url"] or row["youtube_id"]
        if agent:
            summary = f"{agent} · #{ids[0]} · {summary}"
        receipt["undo_id"] = remember(db, "agent delete" if agent else action, summary, before)
    else:
        after = capture(db, action, ids)
        if action in RELATIONS:
            old, new = keyed(action, before), keyed(action, after)
            before = [r for k, r in old.items() if new.get(k) != r]
            after = [r for k, r in new.items() if old.get(k) != r]
            ids = list({r["item_id"] for r in before + after})
        views_after = view_specs(db, views or ())
        if before != after or views_before != views_after:
            if action == "episodes":
                summary = f"Episode progress · item #{ids[0]}"
            elif action == "progress":
                summary = (
                    f"Progress · {after[0]['title'] or after[0]['url'] or after[0]['youtube_id']}"
                )
            receipt["undo_id"] = remember(
                db,
                action,
                summary,
                dict(
                    ids=ids,
                    before=before,
                    after=after,
                    views_before=views_before,
                    views_after=views_after,
                ),
            )


def surviving_memberships(db, memberships):
    """Ignore only permanently missing IDs. A recoverable member must return first."""
    from management import StaleEdit

    members = {row["item_id"] for row in memberships}
    live = {
        row[0]
        for row in db.execute(
            "SELECT id FROM items WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(list(members)),),
        )
    }
    missing = members - live
    if (
        missing
        and db.execute(
            """SELECT 1 FROM recycle AS r,
            json_each(r.data, CASE r.action WHEN 'merge' THEN '$.drop.items' ELSE '$.items' END) AS item
            WHERE r.action IN ('delete', 'agent delete', 'merge')
              AND json_extract(item.value, '$.id') IN (SELECT value FROM json_each(?))
            LIMIT 1""",
            (json.dumps(list(missing)),),
        ).fetchone()
    ):
        raise StaleEdit("Restore the missing group members or undo their merges first.")
    return [row for row in memberships if row["item_id"] in live]


def undo(db, key):
    row = db.execute("SELECT action,data FROM recycle WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("That change is no longer available.")
    action, raw = row
    data = json.loads(raw)
    if action == "merge":
        from work_merge import undo as undo_merge

        data = undo_merge(db, data)
        action = "delete"
    if action == "delete group":
        data["memberships"] = surviving_memberships(db, data["memberships"])
    if action in ("delete", "agent delete", "delete group"):
        # Only use schema-derived columns, never identifiers from imported data.
        for table in (
            "topics",
            "recommendation_sessions",
            "items",
            "memberships",
            "item_tags",
            "watch_later",
            "evidence",
            "playback",
        ):
            columns = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
            records = data.get(table, [])
            if table == "watch_later":
                records.sort(key=lambda r: r["position"])
            for record in records:
                # A group may have been permanently removed while this item
                # was in the bin. Restore the item and surviving memberships.
                if (
                    table == "memberships"
                    and action in ("delete", "agent delete")
                    and not db.execute(
                        "SELECT 1 FROM topics WHERE id=?", (record["group_id"],)
                    ).fetchone()
                ):
                    continue
                if table == "recommendation_sessions":
                    current = db.execute(
                        "SELECT * FROM recommendation_sessions WHERE id=?", (record["id"],)
                    ).fetchone()
                    if current and dict(current) == record:
                        continue
                if table in ("items", "playback"):
                    record["revision"] += 1
                if table == "items":
                    record["edit_version"] += 1
                if (
                    table == "watch_later"
                    and db.execute(
                        "SELECT 1 FROM watch_later WHERE position=?", (record["position"],)
                    ).fetchone()
                ):
                    db.execute(
                        "UPDATE watch_later SET position=position+1 WHERE position>=?",
                        (record["position"],),
                    )
                db.execute(
                    f"INSERT INTO {table} VALUES({','.join('?' for _ in columns)})",
                    [record[c] for c in columns],
                )
    elif action == "agent edit":
        from management import undo_agent_edit

        undo_agent_edit(db, data)
    else:
        ids = data["ids"]
        expected_views = {v["id"]: v["spec"] for v in data["views_after"]}
        for view in view_specs(db, expected_views):
            if view["spec"] != expected_views[view["id"]]:
                raise ValueError("A later edit conflicts. Undo the newer change first.")
        current = capture(db, action, ids)
        if action in RELATIONS:
            current = keyed(action, current)
            after = keyed(action, data["after"])
            before = keyed(action, data["before"])
            changed = after.keys() | before.keys()
            conflict = any(current.get(k) != after.get(k) for k in changed)
        else:
            conflict = current != data["after"]
        if conflict:
            raise ValueError("A later edit conflicts. Undo the newer change first.")
        db.executemany("UPDATE saved_views SET spec=:spec WHERE id=:id", data["views_before"])
        if action in RELATIONS:
            table, field = RELATIONS[action]
            db.executemany(
                f"DELETE FROM {table} WHERE item_id=? AND {field}=?",
                after.keys() - before.keys(),
            )
            for relation, r in before.items():
                if action == "tag" and relation in after:
                    # Only tags have mutable fields outside the primary key.
                    # Restore spelling in place so the indexed key survives.
                    db.execute(
                        """UPDATE item_tags SET name=:name,source=:source
                           WHERE item_id=:item_id AND tag_key=:tag_key""",
                        r,
                    )
                elif action == "tag":
                    db.execute("INSERT INTO item_tags VALUES (:item_id,:tag_key,:name,:source)", r)
                else:
                    db.execute("INSERT INTO memberships VALUES (:item_id,:group_id)", r)
        else:
            sql = {
                "rate": "rating=:rating",
                "favorite": "favorite=:favorite",
                "progress": "progress=:progress,status=:status",
                "episodes": "status=:status,screen=json_set(screen,'$.watched_episodes',json(:watched))",
                "status": "status=:status,finished=:finished",
                "finished": "finished=:finished",
                "refresh": "metadata_status=:metadata_status,next_refresh=:next_refresh,failure=:failure,revision=revision+1",
            }[action]
            db.executemany(f"UPDATE items SET {sql} WHERE id=:id", data["before"])
    db.execute("DELETE FROM recycle WHERE id=?", (key,))


def routes(app, library):
    from browse import Browse, conditions
    from library import tag_name

    class View(BaseModel):
        name: str = Field(min_length=1, max_length=80)
        kind: Literal["smart", "search"]
        spec: Browse

    @app.post("/views")
    def save(body: View):
        name = body.name.strip()
        if not name:
            raise ValueError("Name this view.")
        conditions(body.spec)
        with library.transaction() as db:
            if db.execute("SELECT count(*) FROM saved_views").fetchone()[0] >= 100:
                raise ValueError("Remove an unused view first.")
            db.execute(
                "INSERT INTO saved_views(name,kind,spec) VALUES(?,?,?)",
                (
                    name,
                    body.kind,
                    body.spec.model_dump_json(
                        exclude_defaults=True, exclude={"page", "size", "span"}
                    ),
                ),
            )

    @app.get("/views/{key}")
    def load(key: int):
        with library.connect() as db:
            view = db.execute("SELECT spec FROM saved_views WHERE id=?", (key,)).fetchone()
            if not view:
                raise ValueError("This view was removed.")
            return json.loads(view[0])

    @app.delete("/views/{key}")
    def forget(key: int):
        library.owner_change("DELETE FROM saved_views WHERE id=?", (key,))

    @app.post("/later/{item}")
    def update(item: int, body: Move):
        with library.transaction() as db:
            move(db, item, body)

    @app.get("/recycle")
    def history(offset: int = 0):
        with library.connect() as db:
            return rows(
                db,
                "SELECT id,action,substr(summary,1,140) summary,created FROM recycle ORDER BY id DESC LIMIT 50 OFFSET ?",
                (max(0, offset),),
            )

    @app.post("/recycle/{key}")
    def revert(key: int):
        with library.transaction() as db:
            undo(db, key)

    @app.delete("/recycle/{key}")
    def erase(key: int):
        library.owner_change("DELETE FROM recycle WHERE id=?", (key,))

    @app.delete("/tags")
    def remove(tag: str):
        with library.transaction() as db:
            norm = tag_name(tag).casefold()
            ids = [
                r[0] for r in db.execute("SELECT item_id FROM item_tags WHERE tag_key=?", (norm,))
            ]
            with record_edit(db, "tag", ids):
                db.execute("DELETE FROM item_tags WHERE tag_key=?", (norm,))
