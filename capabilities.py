"""Public MCP contract and local readiness, independent of any saved media."""

import hashlib
import re
from pathlib import Path
from typing import get_args

import management
import media
import semantics
import tunnel_keys
import work_identity
from library import MediaRecommendation, Recommendation
from sessions import SessionDetails


def running_versions():
    # Snapshot once at import. An update on disk must not relabel a running server.
    root = Path(__file__).parent
    schema = (root / "schema.version").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"media-recs-core-[0-9]{1,6}", schema):
        raise ValueError("Invalid schema version.")
    digest = hashlib.sha256(schema.encode())
    # Hash only application sources. Never inspect Git, machine settings or the library.
    for name in (
        "agents",
        "app",
        "capabilities",
        "access",
        "browse",
        "catalog",
        "discovery",
        "insights",
        "library",
        "management",
        "media",
        "musicbrainz",
        "organizer",
        "reports",
        "semantics",
        "sessions",
        "taste",
        "tunnel_keys",
        "work_identity",
    ):
        digest.update((root / f"{name}.py").read_bytes())
    return "dev-" + digest.hexdigest()[:16], schema


BUILD, SCHEMA = running_versions()
API_VERSION = 4


def report(library, operations):
    tmdb = tunnel_keys.tmdb_configuration(timeout=1)
    with library.connect() as db:
        automatic = db.execute("SELECT automatic FROM settings WHERE id=1").fetchone()[0]
        similarity = semantics.readiness(db)
    return {
        "application": "media-recs",
        "build": BUILD,
        "api_version": API_VERSION,
        "schema_version": SCHEMA,
        "media_types": list(get_args(media.MediaType)),
        "operations": operations,
        "fields": {
            "recommend_media": list(MediaRecommendation.model_fields),
            "recommend_videos": list(Recommendation.model_fields),
            "edit_media": list(management.AgentChanges.model_fields),
            "identity": list(work_identity.Identity.model_fields),
            "book": list(work_identity.BookMatch.model_fields),
            "paper": list(work_identity.PaperMatch.model_fields),
            "music": list(work_identity.MusicMatch.model_fields),
            "source": list(work_identity.Source.model_fields),
            "screen": list(media.ScreenMatch.model_fields),
            "season": list(media.Season.model_fields),
            "session": list(SessionDetails.model_fields),
        },
        "permissions": {
            "owner_only": [
                "rating",
                "favorite",
                "status",
                "user_comment",
                "feedback",
                "progress",
                "watched_episodes",
                "restore",
                "permanent_delete",
                "provider_lookup",
                "change_abstract",
                "manage_similarity",
                "merge_items",
                "remove_source",
                "choose_primary_source",
            ],
            "requires_owner_request_and_edit_version": ["edit_media", "recycle_media"],
        },
        "providers": {
            "MusicBrainz": {"configuration": "not_required", "connectivity": "not_verified"},
            "Crossref": {"configuration": "not_required", "connectivity": "not_verified"},
            "Open Library": {"configuration": "not_required", "connectivity": "not_verified"},
            "TMDB": {"configuration": tmdb, "connectivity": "not_verified"},
            "TVmaze": {"configuration": "not_required", "connectivity": "not_verified"},
            "Wikidata": {"configuration": "not_required", "connectivity": "not_verified"},
        },
        "automatic_metadata": "enabled" if automatic else "disabled",
        "similarity": similarity,
    }
