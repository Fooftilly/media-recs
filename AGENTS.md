# yt-recs development

Until the owner declares the first production release, target the current
schema, API and file formats. Do not add migrations, fallback paths or
compatibility layers for earlier development commits. Keep current-format
backup, restore and supported external imports working. Never automatically
delete a user's existing database to handle a schema change.

- Keep the owner FastAPI routes separate from MCP. Only expose reads and
  additive operations to agents. Audit every tool and mark mutations explicitly.
- Reuse library normalization, catalog policy and owner operations. Apply
  identical integrity rules to imports, restores and interactive edits.
- Use one transaction for related writes. Never wait on network I/O in it.
  Check revisions after long operations. Protect pending edits from stale responses.
- Keep owner queries bounded. Keep queue status independent of library pages.
  Maintain FTS triggers and tests when adding searchable fields.
- Use Vue single-file components with local form state and shared request
  composables. Build with Vite and serve through FastAPI.
- Read DEVELOPMENT.md. Add subsystem tests, exercise relevant browser workflows,
  run the documented checks and update the schema notes with schema changes.
