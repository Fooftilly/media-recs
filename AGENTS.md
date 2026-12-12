# yt-recs development

Until the owner declares the first production release, target the current
schema, API and file formats. Do not add migrations, fallback paths or
compatibility layers for earlier development commits. Keep current-format
backup, restore and supported external imports working. Never automatically
delete a user's existing database to handle a schema change.
