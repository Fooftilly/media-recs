"""Review and commit an explicit selection against a single library snapshot."""

import hashlib
import json
from collections import Counter

from pydantic import BaseModel, ConfigDict, Field

import capture
import catalog
import import_rows
import library
import transfer
import work_identity as works
from management import StaleEdit


class Commit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: import_rows.Source
    review: str = Field(pattern="^[a-f0-9]{64}$")
    selected: list[int] = Field(min_length=1, max_length=import_rows.LIMIT)


def keys(record, kind, key, manual):
    page = key if kind == "page" else None
    links = set(works.urls(record.identity, page))
    if kind == "video":
        links.add("video:" + key)
    if manual:
        links.add("manual:" + manual)
    links.update(library.screen_claims(record.screen, page).items())
    # Use normalized links so repeats in a file match the same way as saved items.
    for url in [page, *(s.url for s in record.identity.sources)]:
        if tmdb := capture.tmdb_title(url):
            links.add(("provider", ("TMDB", *tmdb.split("/"))))
        if imdb := library.imdb_title(url):
            links.add(("imdb", imdb))
    return links


def match(db, record, kind, key, manual):
    owner = library.claimed_item(db, kind, manual or key, record.identity, record.screen)
    matches = {owner["id"]} if owner else set()
    if not owner and kind != "page":
        column = library.IDENTITY_COLUMN[kind]
        row = db.execute(
            f"SELECT id,screen FROM items WHERE {column}=?", (manual or key,)
        ).fetchone()
        if row:
            library.check_screen_duplicate(row, record.screen)
            works.validate_duplicate(db, row["id"], record.identity)
            matches.add(row["id"])
    # A catalog title can have several URLs or a structured provider match.
    links = [s.url for s in record.identity.sources]
    if kind == "page":
        links.append(key)
    for link in links:
        if item := capture.known(db, link):
            matches.add(item)
    if record.screen:
        for name, value in library.screen_claims(
            record.screen, key if kind == "page" else None
        ).items():
            if row := library.screen_item(db, {name: value}):
                matches.add(row[0])
    if len(matches) > 1:
        raise ValueError("The supplied identifiers match different saved items.")
    if matches:
        item = matches.pop()
        if not owner and kind == "page":
            works.validate_duplicate(db, item, record.identity)
            if record.screen:
                saved = db.execute("SELECT id,screen FROM items WHERE id=?", (item,)).fetchone()
                library.check_screen_duplicate(saved, record.screen)
        return item


def folded(title):
    return catalog.normalize_phrase(title or "").casefold()


def title_matches(db, rows):
    # One pass over relevant saved titles instead of one scan per incoming row.
    targets = {
        (prepared[0].media_type, folded(prepared[0].title))
        for _, prepared in rows
        if prepared and prepared[0].title.strip()
    }
    matches = {}
    if targets:
        for row in db.execute("""SELECT id,media_type,coalesce(nullif(trim(title),''),
            json_extract(corrections,'$.title'),json_extract(metadata,'$.title'),
            json_extract(screen,'$.title')) FROM items ORDER BY id"""):
            title = (row[1], folded(row[2]))
            if title in targets:
                matches.setdefault(title, f"item #{row[0]}")
    return matches


def identify(db, rows, source):
    titles = title_matches(db, rows)
    seen = {}
    ratings = {}
    excluded = set(source.excluded)
    for info, prepared in rows:
        n = info["number"]
        info.update(checked=False, allowed=False)
        if not prepared:
            continue
        record, kind, key, manual = prepared
        claims = keys(*prepared)
        previous = {seen[value] for value in claims if value in seen}
        try:
            item = match(db, *prepared)
            if len(previous) > 1 or (item and previous):
                raise ValueError("Identifiers point to different rows or saved items.")
            if item:
                saved = db.execute(
                    "SELECT rating,edit_version,youtube_id FROM items WHERE id=?", (item,)
                ).fetchone()
                like = (
                    source.mode == "likes"
                    and saved["youtube_id"] == key
                    and saved["rating"] != "like"
                )
                if like and item in ratings:
                    info.update(
                        state="known", message=f"Repeats the rating change on row {ratings[item]}."
                    )
                    continue
                if like and n not in excluded:
                    ratings[item] = n
                rating = saved["rating"] or "unrated"
                info.update(
                    state="known",
                    id=item,
                    version=saved["edit_version"],
                    allowed=like and n not in excluded,
                    checked=like and not saved["rating"] and n not in excluded,
                    message=f"Item #{item} · {rating} → like"
                    if like
                    else f"Item #{item} · {rating} · unchanged",
                )
                continue
            if previous:
                first = previous.pop()
                other = rows[first - 1][1][0]
                qualifiers = other.identity.qualifier()
                if any(qualifiers.get(k) != v for k, v in record.identity.qualifier().items()):
                    raise ValueError(f"Edition or identifiers differ from row {first}.")
                if record.screen:
                    library.check_screen_duplicate(
                        {
                            "screen": other.screen.model_dump_json() if other.screen else "null",
                            "id": first,
                        },
                        record.screen,
                    )
                info.update(
                    state="known",
                    message=f"Repeats row {first}. Exclude that row and recheck to use this one.",
                )
                continue
        except ValueError as exc:
            info.update(state="conflict", message=import_rows.reason(exc))
            continue
        title = (record.media_type, folded(record.title))
        if title[1] and title in titles:
            info.update(
                state="possible",
                message=f"Same title as {titles[title]}. Select only for a separate item.",
                allowed=True,
            )
        else:
            info.update(state="new", checked=True, allowed=True, message="Ready to add.")
        if n not in excluded:
            seen.update(dict.fromkeys(claims, n))
            if title[1]:
                titles.setdefault(title, f"row {n}")
        else:
            info.update(checked=False, allowed=False)


def plan(db, source, parsed):
    rows, headers, columns, _, archive = parsed
    group = library.group_name(db, source.group_id)
    identify(db, rows, source)
    data = [info for info, _ in rows]
    digest = hashlib.sha256(
        json.dumps([source.model_dump(), group, data], sort_keys=True).encode()
    ).hexdigest()
    return dict(
        rows=data,
        counts=Counter(i["state"] for i in data),
        headers=headers,
        archive=archive,
        columns=columns,
        group=group,
        review=digest,
    )


def commit(store, body):
    source = body.source
    parsed = import_rows.parse(source)
    rows, _, _, sessions, _ = parsed
    selected = set(body.selected)
    if len(selected) != len(body.selected) or not all(1 <= i <= len(rows) for i in selected):
        raise ValueError("Choose distinct rows from this preview.")
    with store.transaction() as db:
        report = plan(db, source, parsed)
        if report["review"] != body.review:
            raise StaleEdit("The file, mappings or matches changed. Recheck and review the rows.")
        latest = db.execute("SELECT coalesce(max(id),0) FROM items").fetchone()[0]
        items = []
        session_ids = set()
        for info, prepared in rows:
            if info["number"] not in selected:
                continue
            if not info["allowed"] or info["number"] in source.excluded:
                raise ValueError(f"Row {info['number']} cannot be imported. Recheck the selection.")
            record = prepared[0]
            if report["group"]:
                record.groups.append(report["group"])
            items.append(record.model_dump())
            if record.session_id:
                session_ids.add(record.session_id)
        archive = dict(
            version=transfer.VERSION,
            items=items,
            groups=[],
            rules=[],
            sessions=[sessions.headers[i].model_dump() for i in sorted(session_ids)],
        )
        result = transfer.apply_records(store, archive, source.mode)
        if result["added"] != sum(
            info["number"] in selected and info["state"] != "known" for info, _ in rows
        ):
            raise StaleEdit("A duplicate appeared. Recheck and review the rows.")
        # AUTOINCREMENT never reuses an ID, so later ones belong to this transaction.
        added = db.execute("SELECT id FROM items WHERE id>? ORDER BY id", (latest,))
        return {**result, "ids": [row[0] for row in added]}


def routes(app, store):
    @app.post("/import/review")
    def preview(source: import_rows.Source):
        parsed = import_rows.parse(source)
        with store.transaction(write=False) as db:
            return plan(db, source, parsed)

    @app.post("/import/commit")
    def save(body: Commit):
        return commit(store, body)

    @app.post("/playlist/preview")
    def playlist(body: transfer.Playlist):
        entries = transfer.playlist_entries(body.url)
        return import_rows.Source(
            format="json",
            group_id=body.group_id,
            text=json.dumps([dict(url=url, title=title) for url, title, _ in entries]),
        )
