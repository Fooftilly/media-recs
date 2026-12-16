"""Local second-order context embeddings. No model download or external requests."""

import json
import logging
import math
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing

import catalog
from catalog import compact

STOP = set(
    "the and for from how this that with into are you your why what its about can will was have".split()
)


BATCH = 64
# A change invalidates every result, including vectors for untouched items.
INVALIDATE = """UPDATE discovery SET indexed=NULL,generation=generation+1,
                maintenance=CASE WHEN maintenance='error' THEN 'error' ELSE 'stale' END,
                wake_at=CASE WHEN maintenance='error' THEN max(wake_at,unixepoch()+2)
                             ELSE unixepoch()+2 END
                WHERE maintenance!='disabled';"""


def install(db):
    db.execute("""CREATE TABLE embeddings(
       item_id INTEGER PRIMARY KEY REFERENCES items ON DELETE CASCADE)""")
    db.execute("""CREATE TABLE embedding_weights(
        item_id INTEGER NOT NULL REFERENCES embeddings ON DELETE CASCADE,
        coordinate INTEGER NOT NULL, weight REAL NOT NULL,
        PRIMARY KEY(item_id,coordinate)) WITHOUT ROWID""")
    db.execute("CREATE INDEX embedding_context ON embedding_weights(coordinate,item_id,weight)")
    for table, key in (("items", "id"), ("item_tags", "item_id")):
        for event, alias in (("INSERT", "NEW"), ("DELETE", "OLD")):
            db.execute(f"""CREATE TRIGGER embed_{table}_{event} AFTER {event} ON {table}
              BEGIN DELETE FROM embeddings WHERE item_id={alias}.{key};
              {INVALIDATE} END""")
    ensure_update_triggers(db)


# Use the same projection for indexing and for trigger comparisons. Limit each
# long text independently so a long overview cannot crowd out all other fields.
COLUMNS = "kind,media_type,title,creator,channel_hint,metadata,corrections,screen,identity"
META = "json_patch(metadata,corrections)"
CONTENT = f"""json_array(title, {catalog.channel_field("channel")},
          json_extract({META},'$.title'), json_extract(screen,'$.title'),
          json_extract(screen,'$.original_title'), json_extract(screen,'$.genres'),
          substr(json_extract(screen,'$.overview'),1,1600),
          json_extract(identity,'$.music.title'),json_extract(identity,'$.music.album'),
          json_extract(identity,'$.music.artists[0].name'),json_extract(identity,'$.music.note'),
          json_extract(identity,'$.paper.title'),
          (SELECT group_concat(value,' ') FROM json_each(identity,'$.paper.authors')),
          json_extract(identity,'$.paper.publication'),substr(json_extract(identity,'$.paper.abstract'),1,1600),
          json_extract(identity,'$.book.title'),
          (SELECT group_concat(value,' ') FROM json_each(identity,'$.book.authors')),
          substr(json_extract(identity,'$.book.description'),1,1600),
          substr(json_extract({META},'$.description'),1,1600))"""


def projected(row):
    fields = ",".join(f"{row}.{field} AS {field}" for field in COLUMNS.split(","))
    return f"(SELECT {CONTENT} FROM (SELECT {fields}))"


def ensure_update_triggers(db):
    changed = False
    for table, key, columns, condition in (
        ("items", "id", COLUMNS, f"{projected('OLD')} IS NOT {projected('NEW')}"),
        (
            "item_tags",
            "item_id",
            "item_id,tag_key",
            "OLD.item_id IS NOT NEW.item_id OR OLD.tag_key IS NOT NEW.tag_key",
        ),
    ):
        name = f"embed_{table}_UPDATE"
        sql = f"""CREATE TRIGGER {name} AFTER UPDATE OF {columns} ON {table}
              WHEN (SELECT maintenance!='disabled' FROM discovery) AND ({condition})
              BEGIN DELETE FROM embeddings WHERE item_id IN (OLD.{key},NEW.{key});
              {INVALIDATE} END"""
        current = db.execute(
            "SELECT sql FROM sqlite_schema WHERE type='trigger' AND name=?", (name,)
        ).fetchone()
        if not current or current[0] != sql:
            db.execute(f"DROP TRIGGER IF EXISTS {name}")
            db.execute(sql)
            changed = True
    if changed:
        # Persisted vectors may have been built with a different content projection.
        db.execute(INVALIDATE)


def readiness(db):
    state, vectors = db.execute(
        """SELECT CASE WHEN maintenance='building' AND wake_at<=unixepoch()
                    THEN 'stale' ELSE maintenance END,
                   EXISTS(SELECT 1 FROM embeddings) FROM discovery WHERE id=1"""
    ).fetchone()
    if state == "current":
        return "ready" if vectors else "empty"
    return state


def status(db):
    result = dict(
        db.execute("""SELECT indexed,(SELECT count(*) FROM embeddings) vectors,
                         (SELECT count(*) FROM items) total FROM discovery""").fetchone()
    )
    result["state"] = readiness(db)
    result["stale"] = result["state"] in ("stale", "building", "error")
    return result


def clear(db):
    db.execute("""UPDATE discovery SET indexed=NULL,generation=generation+1,
                  maintenance='disabled',wake_at=0""")
    db.execute("DELETE FROM embeddings")


def schedule(db):
    db.execute("""UPDATE discovery SET indexed=NULL,generation=generation+1,
                  maintenance='stale',wake_at=0""")


def tokens(text):
    return frozenset(w for w in re.findall(r"[^\W_]{3,40}", text.casefold())[:160] if w not in STOP)


def encode(terms, index, count):
    # Pool shared document contexts, including those connecting disjoint words.
    values = Counter()
    for word in sorted(terms):
        seen = [
            row[0]
            for row in index.execute(
                "SELECT item FROM terms WHERE word=? ORDER BY item LIMIT 97", (word,)
            )
        ]
        if len(seen) > 96:
            continue
        weight = math.log((count + 1) / len(seen)) / math.sqrt(len(seen))
        for context in seen:
            values[context] += weight
    sparse = values.most_common(96)
    norm = math.sqrt(sum(v * v for _, v in sparse))
    return [(k, round(v / norm, 7)) for k, v in sparse] if norm else []


class Superseded(ValueError):
    """A catalog edit, another build, or disable invalidated this claim."""


def check(db, generation):
    if not db.execute(
        "SELECT 1 FROM discovery WHERE generation=? AND maintenance='building'", (generation,)
    ).fetchone():
        raise Superseded("Library changed during indexing. Check Discovery for current status.")


def documents(library, generation, stop):
    after = 0
    while True:
        if stop and stop.is_set():
            return
        with library.transaction(write=False) as db:
            check(db, generation)
            rows = db.execute(
                f"""SELECT id, {CONTENT},
                (SELECT group_concat(tag_key,' ') FROM
                  (SELECT tag_key FROM item_tags WHERE item_id=items.id ORDER BY tag_key LIMIT 160))
                FROM items WHERE id>? ORDER BY id LIMIT ?""",
                (after, BATCH),
            ).fetchall()
        if not rows:
            return
        yield {
            key: tokens(tags or "")
            | frozenset().union(*(tokens(v) for v in json.loads(fields) if isinstance(v, str)))
            for key, fields, tags in rows
        }
        after = rows[-1][0]


def rebuild(library, generation, stop):
    # An unnamed SQLite database can spill to disk without keeping the
    # vocabulary in Python memory or adding private text to library backups.
    with closing(sqlite3.connect("")) as index:
        index.execute(
            "CREATE TABLE terms(word TEXT,item INTEGER,PRIMARY KEY(word,item)) WITHOUT ROWID"
        )
        return build_batches(library, generation, stop, index)


def build_batches(library, generation, stop, index):
    count = 0
    renew = time.monotonic() + 30
    for batch in documents(library, generation, stop):
        count += len(batch)
        index.executemany(
            "INSERT INTO terms VALUES(?,?)",
            ((word, item) for item, terms in batch.items() for word in terms),
        )
        if time.monotonic() >= renew:
            with library.transaction() as db:
                check(db, generation)
                db.execute("UPDATE discovery SET wake_at=unixepoch()+60")
            renew = time.monotonic() + 30

    # Partial rows stay invisible until the final generation check publishes them.
    for batch in documents(library, generation, stop):
        vectors = {key: encode(terms, index, count) for key, terms in batch.items()}
        with library.transaction() as db:
            check(db, generation)
            db.executemany("DELETE FROM embeddings WHERE item_id=?", ((k,) for k in batch))
            db.executemany(
                "INSERT INTO embeddings VALUES(?)", ((k,) for k, v in vectors.items() if v)
            )
            db.executemany(
                "INSERT INTO embedding_weights VALUES(?,?,?)",
                ((key, coord, w) for key, vector in vectors.items() for coord, w in vector),
            )
            db.execute("UPDATE discovery SET wake_at=unixepoch()+60")
    with library.transaction() as db:
        check(db, generation)
        if stop and stop.is_set():
            schedule(db)
        else:
            db.execute("""UPDATE discovery SET indexed=CURRENT_TIMESTAMP,
                          maintenance='current',wake_at=0""")
        return status(db)


DUE = "maintenance IN ('stale','error','building') AND wake_at<=unixepoch()"


def build(library):
    return refresh(library, manual=True)


def refresh(library, *, manual=False, stop=None):
    # Only an explicit owner build may enable the index. The worker rechecks
    # eligibility under the write lock, even if its preceding poll saw stale data.
    with library.transaction() as db:
        if manual:
            schedule(db)
        row = db.execute(f"""UPDATE discovery SET generation=generation+1,
            maintenance='building',wake_at=unixepoch()+60 WHERE {DUE} RETURNING generation""").fetchone()
        if not row:
            return
        generation = row[0]
    try:
        return rebuild(library, generation, stop)
    except Superseded:
        if manual:
            raise
    except Exception:
        with library.transaction() as db:
            db.execute(
                """UPDATE discovery SET maintenance='error',wake_at=unixepoch()+30
                          WHERE generation=? AND maintenance='building'""",
                (generation,),
            )
        raise


def worker(library, stop):
    # A single durable pending state coalesces changes across processes.
    while not stop.wait(1):
        try:
            with library.connect() as db:
                due = db.execute(f"SELECT {DUE} FROM discovery").fetchone()[0]
            if due:
                refresh(library, stop=stop)
        except Exception:
            logging.getLogger(__name__).exception("Local similarity refresh failed")


def find(library, db, item, limit):
    summary = status(db)
    row = db.execute("SELECT 1 FROM embeddings WHERE item_id=?", (item,)).fetchone()
    if summary["indexed"] is None or not row:
        return dict(
            index=summary,
            items=[],
            message={
                "disabled": "Enable local similarity in Discovery.",
                "stale": "Waiting for an automatic refresh.",
                "building": "Building the local index.",
                "error": "Refresh failed. An automatic retry is scheduled.",
            }.get(summary["state"], "This item has no indexed terms."),
        )
    # Probe only the source vector's coordinates. SQLite ranks the sparse
    # dot products before any item is loaded into the owner or MCP response.
    best = db.execute(
        f"""WITH scores AS MATERIALIZED (
               SELECT round(min(1.0,sum(src.weight*peer.weight)),5) AS score,peer.item_id
               FROM embedding_weights AS src
               JOIN embedding_weights AS peer ON peer.coordinate=src.coordinate
               WHERE src.item_id=? AND peer.item_id!=src.item_id
               GROUP BY peer.item_id HAVING sum(src.weight*peer.weight)>0
           )
           SELECT score,item_id FROM scores JOIN items ON items.id=scores.item_id
           WHERE {catalog.saved_eligibility(db)}
           ORDER BY score DESC,item_id DESC LIMIT ?""",
        (item, limit),
    ).fetchall()
    results = []
    if best:
        rows = {r["id"]: compact(r) for r in library.items(ids=[i for _, i in best], full=False)}
        results = [dict(rows[i], similarity=s) for s, i in best]
    return dict(index=summary, items=results)
