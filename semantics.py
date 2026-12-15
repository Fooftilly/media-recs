"""Local second-order context embeddings. No model download or external requests."""

import math
import re
from collections import Counter, defaultdict

from catalog import BLOCKED_VIDEO, compact

STOP = set(
    "the and for from how this that with into are you your why what its about can will was have".split()
)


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
              UPDATE discovery SET generation=generation+1;
              UPDATE discovery SET indexed=NULL WHERE indexed IS NOT NULL; END""")
    ensure_update_triggers(db)


def metadata_text(row):
    effective = f"json_patch({row}.metadata,{row}.corrections)"
    return f"""coalesce(json_extract({effective},'$.title'),'')||' '||
            substr(coalesce(json_extract({effective},'$.description'),''),1,1600)"""


def ensure_update_triggers(db):
    # Maintain these derived index definitions on open as well as on creation.
    # Assigning metadata alone says nothing about whether the corpus changed.
    for table, key, columns, condition in (
        (
            "items",
            "id",
            "title,creator,metadata,corrections",
            f"OLD.title IS NOT NEW.title OR OLD.creator IS NOT NEW.creator OR ({metadata_text('OLD')}) IS NOT ({metadata_text('NEW')})",
        ),
        (
            "item_tags",
            "item_id",
            "item_id,tag_key",
            "OLD.item_id IS NOT NEW.item_id OR OLD.tag_key IS NOT NEW.tag_key",
        ),
    ):
        name = f"embed_{table}_UPDATE"
        sql = f"""CREATE TRIGGER {name} AFTER UPDATE OF {columns} ON {table}
              WHEN {condition}
              BEGIN DELETE FROM embeddings WHERE item_id IN (OLD.{key},NEW.{key});
              UPDATE discovery SET generation=generation+1;
              UPDATE discovery SET indexed=NULL WHERE indexed IS NOT NULL; END"""
        current = db.execute(
            "SELECT sql FROM sqlite_schema WHERE type='trigger' AND name=?", (name,)
        ).fetchone()
        if not current or current[0] != sql:
            db.execute(f"DROP TRIGGER IF EXISTS {name}")
            db.execute(sql)


def index_state(indexed, has_vectors):
    if indexed is None:
        return "stale" if has_vectors else "disabled"
    return "ready" if has_vectors else "empty"


def readiness(db):
    # Capabilities need neither a corpus scan nor private counts or timestamps.
    return index_state(
        *db.execute(
            "SELECT indexed, EXISTS(SELECT 1 FROM embeddings) FROM discovery WHERE id=1"
        ).fetchone()
    )


def status(db):
    result = dict(
        db.execute("""SELECT indexed,(SELECT count(*) FROM embeddings) vectors,
                         (SELECT count(*) FROM items) total FROM discovery""").fetchone()
    )
    result["stale"] = index_state(result["indexed"], result["vectors"]) == "stale"
    return result


def clear(db):
    db.execute("DELETE FROM embeddings")
    db.execute("UPDATE discovery SET indexed=NULL,generation=generation+1")


def tokens(text):
    return frozenset(w for w in re.findall(r"[^\W_]{3,40}", text.casefold())[:160] if w not in STOP)


def encode(documents):
    # A term's embedding is the set of documents where it occurs. A document
    # pools its terms' contexts, including shared contexts for disjoint words.
    index = defaultdict(list)
    for item, terms in documents.items():
        for word in terms:
            if len(index[word]) <= 96:
                index[word].append(item)
    for item, terms in documents.items():
        values = Counter()
        for word in sorted(terms):
            seen = index[word]
            if len(seen) > 96:
                continue
            weight = math.log((len(documents) + 1) / len(seen)) / math.sqrt(len(seen))
            for context in seen:
                values[context] += weight
        sparse = values.most_common(96)
        norm = math.sqrt(sum(v * v for _, v in sparse))
        if norm:
            yield item, [(k, round(v / norm, 7)) for k, v in sparse]


def build(library):
    with library.transaction(write=False) as db:
        generation = db.execute("SELECT generation FROM discovery").fetchone()[0]
        documents = {
            key: tokens(text)
            for key, text in db.execute(f"""SELECT id,
            title||' '||creator||' '||coalesce((SELECT group_concat(tag_key,' ') FROM item_tags WHERE item_id=items.id),'')||
            ' '||{metadata_text("items")}
            FROM items ORDER BY id""")
        }
    vectors = list(encode(documents))
    with library.transaction() as db:
        if db.execute("SELECT generation FROM discovery").fetchone()[0] != generation:
            raise ValueError("Library changed during indexing. Try again.")
        clear(db)
        db.executemany("INSERT INTO embeddings VALUES(?)", ((key,) for key, _ in vectors))
        db.executemany(
            "INSERT INTO embedding_weights VALUES(?,?,?)",
            ((key, coordinate, weight) for key, vector in vectors for coordinate, weight in vector),
        )
        db.execute("UPDATE discovery SET indexed=CURRENT_TIMESTAMP")
        return status(db)


def find(library, db, item, limit):
    summary = status(db)
    row = db.execute("SELECT 1 FROM embeddings WHERE item_id=?", (item,)).fetchone()
    if summary["indexed"] is None or not row:
        return dict(
            index=summary,
            items=[],
            message="Build or refresh the local index in Discovery. Items need a title, tags or description.",
        )
    # Probe only the source vector's coordinates. SQLite ranks the sparse
    # dot products before any item is loaded into the owner or MCP response.
    best = db.execute(
        f"""SELECT round(min(1.0,sum(src.weight*peer.weight)),5) AS score,peer.item_id
           FROM embedding_weights AS src
           JOIN embedding_weights AS peer ON peer.coordinate=src.coordinate
           JOIN items ON items.id=peer.item_id
           WHERE src.item_id=? AND peer.item_id!=src.item_id AND NOT {BLOCKED_VIDEO}
           GROUP BY peer.item_id HAVING sum(src.weight*peer.weight)>0
           ORDER BY score DESC,peer.item_id DESC LIMIT ?""",
        (item, limit),
    ).fetchall()
    results = []
    if best:
        rows = {r["id"]: compact(r) for r in library.items(ids=[i for _, i in best], full=False)}
        results = [dict(rows[i], similarity=s) for s, i in best]
    return dict(index=summary, items=results)
