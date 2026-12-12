"""Local second-order context embeddings. No model download or external requests."""

import json
import math
import re
from collections import Counter, defaultdict
from heapq import nlargest

from catalog import compact

STOP = set(
    "the and for from how this that with into are you your why what its about can will was have".split()
)


def install(db):
    db.execute("""CREATE TABLE embeddings(
       item_id INTEGER PRIMARY KEY REFERENCES items ON DELETE CASCADE, vector TEXT NOT NULL)""")
    for table, key, events in (
        ("items", "id", ("INSERT", "DELETE", "UPDATE OF title,creator,metadata,corrections")),
        ("item_tags", "item_id", ("INSERT", "DELETE", "UPDATE")),
    ):
        for event in events:
            alias = "OLD" if event == "DELETE" else "NEW"
            db.execute(f"""CREATE TRIGGER embed_{table}_{event.split()[0]} AFTER {event} ON {table}
              BEGIN DELETE FROM embeddings WHERE item_id={alias}.{key};
              UPDATE discovery SET generation=generation+1;
              UPDATE discovery SET indexed=NULL WHERE indexed IS NOT NULL; END""")


def status(db):
    result = dict(
        db.execute("""SELECT indexed,(SELECT count(*) FROM embeddings) vectors,
                         (SELECT count(*) FROM items) total FROM discovery""").fetchone()
    )
    result["stale"] = result["indexed"] is None and result["vectors"] > 0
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
            yield item, json.dumps({k: round(v / norm, 7) for k, v in sparse})


def build(library):
    with library.transaction(write=False) as db:
        generation = db.execute("SELECT generation FROM discovery").fetchone()[0]
        documents = {
            key: tokens(text)
            for key, text in db.execute("""SELECT id,
            title||' '||creator||' '||coalesce((SELECT group_concat(tag_key,' ') FROM item_tags WHERE item_id=items.id),'')||
            ' '||coalesce(json_extract(json_patch(metadata,corrections),'$.title'),'')||' '||
            substr(coalesce(json_extract(json_patch(metadata,corrections),'$.description'),''),1,1600)
            FROM items ORDER BY id""")
        }
    vectors = list(encode(documents))
    with library.transaction() as db:
        if db.execute("SELECT generation FROM discovery").fetchone()[0] != generation:
            raise ValueError("Library changed during indexing. Try again.")
        clear(db)
        db.executemany("INSERT INTO embeddings VALUES(?,?)", vectors)
        db.execute("UPDATE discovery SET indexed=CURRENT_TIMESTAMP")
        return status(db)


def find(library, db, item, limit):
    summary = status(db)
    row = db.execute("SELECT vector FROM embeddings WHERE item_id=?", (item,)).fetchone()
    if summary["indexed"] is None or not row:
        return dict(
            index=summary,
            items=[],
            message="Build or refresh the local index in Discovery. Items need a title, tags or description.",
        )
    vector = json.loads(row[0])

    def scores():
        for key, encoded in db.execute(
            "SELECT item_id,vector FROM embeddings WHERE item_id!=?", (item,)
        ):
            score = sum(v * vector.get(k, 0) for k, v in json.loads(encoded).items())
            if score > 0:
                yield round(min(score, 1), 5), key

    best = nlargest(limit, scores())
    results = []
    if best:
        rows = {r["id"]: compact(r) for r in library.items(ids=[i for _, i in best], full=False)}
        results = [dict(rows[i], similarity=s) for s, i in best]
    return dict(index=summary, items=results)
