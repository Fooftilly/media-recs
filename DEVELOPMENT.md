# Development

Use Python 3.12, uv, Node 24 and npm. Set a separate development database
before setup. The Linux launcher creates a virtual environment without
bundling pip. Use uv to manage packages in that environment.

```sh
export YT_RECS_DB="$PWD/dev.sqlite3"
./start.py --prepare
uv sync --locked --inexact
. .venv/bin/activate
python app.py
```

The owner process serves the built UI at http://127.0.0.1:8793. In a second
terminal, run `npm run build -- --watch` and reload after editing Vue files.
Restart FastAPI for Python changes. For MCP use the guided ChatGPT launcher or a separate client as described in
the README. Deploy the Python modules, `pyproject.toml`, `uv.lock` and built `dist/` together.
Node runs yt-dlp scripts. Vite and the browser test tools are build-time dependencies.

## Responsibilities

| Module | Responsibility |
| --- | --- |
| start.py | Linux owner launcher, optional Git fast-forward, environment setup, UI build checks and diagnostics |
| tunnel_keys.py | Optional per-tunnel Linux Secret Service storage through the system secret-tool |
| chatgpt_setup.py | Optional tunnel-client installation, guided prompts, stdio configuration and polling checks |
| app.py | Loopback listeners, authentication middleware, static assets, error responses and worker lifetime |
| owner_routes.py, management.py | Owner HTTP inputs and shared owner operations such as bulk edits and settings |
| capture.py, web/public/assets/capture | Active-tab WebExtension, isolated capture keys, match checks and owner saves |
| companion.py, web/public/assets/yt-recs.user.js | Owner-managed browser keys and explicit saves from YouTube |
| agents.py, access.py | Official MCP SDK tools, identity, named credentials and audit outcomes |
| work_identity.py, work_merge.py | Identity validation, indexed source claims, owner merge review and undo |
| library.py | Link identity, schema initialization, connection scope, shared inserts and item hydration |
| sessions.py | Batch details, indexed session history, portable session validation and ID remapping |
| taste.py | Owner profile validation, revision checks and the shared feedback vocabulary |
| catalog.py | FTS projection, filter predicates, corrections, rule identity and exclusion policy |
| insights.py | On-demand GET /insights, GET /insights/library for the owner's own totals, and read-only MCP statistics. Compute totals before grouping so tags cannot inflate the denominator. |
| browse.py | Owner query windows, stable sorting, counts, queue status and dashboard data |
| metadata.py | Worker claims, bounded subprocesses, web-page extraction |
| thumbnails.py | Owner-only image downloads, privacy checks, concurrency and time limits |
| open_library.py | Explicit book searches and edition review |
| musicbrainz.py | MusicBrainz identity validation, explicit searches and release track lists |
| crossref.py | Owner DOI lookups, paper search and Crossref record parsing |
| provider_http.py | HTTP limits and separate queues and caches for each catalog |
| import_rows.py, import_review.py | Owner import mapping, preview, match checks and atomic selection |
| transfer.py, manage.py | Portable imports and exports, explicit playlist and caption requests, offline snapshots and diagnostics |
| web/App.vue, web/components | Application shell, feature panels, item controls and dialogs |
| web/api.js, web/useRequests.js | Authenticated fetch, stale response checks, cancellation, retry and polling |
| web/useLibrary.js, web/useEditor.js | Shared browsing state, selection, cross-tab events and isolated editor drafts |

Every color in the styles is a `:root` variable with a light and a dark value
through `light-dark()`. web/theme.js stores the owner's choice in this browser
and sets `data-theme`. Keep white text only on fixed accent or cover colors.
The document title names the current page and returns to a neutral value on lock.
Cards show rating, status, saving and comments. Put other item actions in the
**More actions** block, which the item page renders open. RatingControls is one
tab stop with arrow keys. List rows use the same component with a compact class.
Use one icon per meaning across cards and navigation.

Continue uses the library window and its existing media, filter, history
and selection lifecycle. Keep `continue_view` in the structured tab snapshot.
The owner and audited MCP `list_saved` share `browse.item_window`. Apply
visibility and filters before counting or paging. Order by stored queue
position or date added, with item ID as the final tie-breaker. Read progress
for the returned IDs only. Never call the companion resume action for a
read because it can create a playback row. The owner can clamp stale pages.
MCP returns an empty page past the end to prevent repeating the last batch.
Return compact identities and progress to MCP without owner dashboard data.

Register MCP tools with the local `@tool()` decorator in `agents.build_mcp`.
Use `@tool(mutation=True)` for writes. The declaration drives audit transactions,
the SDK read-only hint and the operation list in `get_capabilities`. Keep
argument names and nested field lists aligned with the registered input
schemas. Expose only the agent models for writes. The tests compare the
report with `tools/list` and check the expected write boundary.

`capabilities.BUILD` is a short digest of selected MCP sources and the schema
marker, captured at import. Include new MCP implementation files in the
digest. Bump `API_VERSION` when the application contract changes independently
of SQLite. Keep readiness live and bounded. Use only the automatic setting
and an existence check for local vectors. Check TMDB configuration with the
local Secret Service metadata query and a one-second timeout. Never return
helper output, private identifiers, local paths or library records. Never
fetch a secret, contact a provider or run index maintenance for this read.

Only the owner app mounts management and transfer routes. Never share the
owner key with an agent. A named credential authenticates MCP and is checked
again by digest inside the tool transaction. Local shared-key and stdio
access are separate trusted entry points. Revocation blocks subsequent
calls. An operation already inside its transaction can finish.

Desktop launch uses the same checkout lock, database selection, setup,
owner shutdown and tunnel supervisor as a terminal launch. Keep installation
independent of dependencies and never install system-wide. Terminal mode
keeps explicit prompts and Ctrl+C available. The existing Agents panel
provides tunnel status, so a separate tray process would duplicate supervision.

Only the desktop owner process enables POST /pair. After a successful
loopback bind, issue a short-lived, single-use terminal challenge and open
the public pairing page with no URL credentials. Check the direct loopback
peer, exact Host and Origin before spending an attempt. Consume the code
under a lock. Do not use forwarded headers. The authenticated tab uses the
normal owner lifecycle. Never pass the code or owner key to the opener,
launcher preferences, tunnel, MCP or companion. Test with disposable
libraries, isolated desktop directories and simulated browser openers.

A remembered browser gets its own key with the owner: digest prefix. Accept
it only on the owner listener and check it on every request. It expires 90
days after creation. Issue one only to a session with the startup key, never
to another remembered browser. Keep it in local storage, not in a cookie,
because browsers send cookies for 127.0.0.1 to every port. A browser
has one key. A tab that signs in later reuses it, so revoking it signs out
every tab that remembers the browser. Report a busy database as 503, since a
401 makes the browser forget its key. Without this
option a new tab asks for the key again on purpose. If open tabs answered
requests for the startup key, a program that took the port of a stopped app
could ask them for it. The loopback bind, Origin and Host checks still apply.
The accepted risks are in the README under Sign in. `web/ownerKey.js` is the
only code that reads or writes either stored key.

The general capture extension uses a toolbar popup instead of the YouTube
userscript. It needs no all-sites script, background worker or history
permission. Keep the public ZIP allowlist in capture.py in sync with the
extension files in dist/assets/capture. Never package a credential.
The capture: digest prefix shares the credentials table and backup cleanup.
Only the owner can issue or revoke a key. The key grants POST /capture/page
on the owner listener only. Accept extension origins or no Origin, reject
ordinary web origins and do not enable CORS. Verify the capture digest again
inside the write transaction. Record the operation and outcome without the
URL, title, tags or token.

Preview and save share URL normalization, work claims and screen checks.
Only direct TMDB movie and TV title pages match by namespace and ID.
Offer up to three same-type title matches for review. A separate save must
confirm the current candidates. Recheck matches under the write lock.
Always use the shared owner insert with skip_known. Apply optional tags
and initial status only on insertion. Recognition or retry must never
modify feedback, original sources, group membership or recommendation data.

Only the owner may replace the grants of an existing browser key. Compare
the previous grants under the write lock and reject stale edits. The
permissions action returns only the authenticated browser name and grants.
The block_channel grant permits an explicit channel-ID exclusion only.
The public userscript contains no per-user data. The rate grant allows
an atomic save_rate action. The status grant reads saved and rated flags only.
The tag_suggestions grant reads up to 12 matching labels per nonempty prefix.
Bind drafts to the panel's library. Finish validated playback events for the
original video after navigation. Recheck pairing and opt-ins before each
write. Wait for automatic writes before restart. Store a per-item revision in
playback and return it on resume and every successful write. Every
position, including zero, must match the autoincrement item ID and current
revision inside the write transaction. Resume registers an initial zero
position if absent. Recycle undo advances the restored playback revision.
Portable replacement allocates new item IDs. Automatic completion must use
the original item ID and playback revision. Reset playback, increment its
revision and mark pending or in-progress videos watched in one transaction. Never retry
a stale completion against a fresh target. The watched grant allows
watch_target to register a baseline and return only that ID and revision.
Validate both inside the complete transaction. If an end overlaps an
unresolved progress lookup, request the watched target at the end event.
Only an explicit progress permission denial can use this fallback. A stale
revision or an uncertain request outcome cancels completion.
The manual watched action changes status only. Bind result card labels to
the current pairing without exposing the key in the document.
Keep automatic opt-ins and the offline queue ID together under a fresh
pairing ID. Recheck the pairing and settings revision after confirmation.
Discard only the queue that was selected when the dialog opened.
Restart and completion write zero and advance the revision even if no position
was saved. Confirm restart against a fresh read. Automatic completion uses
the session revision and must never retry a stale write. Resume at zero
keeps the current player time and accepts the latest revision.
Browser requests use POST /companion/videos and /companion/action on the owner listener. The middleware
checks its browser key before dispatch. Each action rechecks the key and any required scope under
the same lock as the operation and history event. Browser grants reference credentials and playback references items. Both cascade on deletion.
Browser credentials use a youtube: prefix on the stored digest so the MCP
lookup cannot match them. Both types share the credential name constraint
and the backup restore cleanup. The browser test uses a local YouTube
fixture, a simulated userscript API and the real disposable owner app.

### Python setup and updates

Declare Python dependencies only in `pyproject.toml`. Keep runtime pins in
`project.dependencies` and development tools in `dependency-groups.dev`.
The project runs from the checkout. CI uses uv 0.11.33 and Python 3.12.
The universal `uv.lock` records versions, platform markers and SHA-256
hashes of releases. Keep the lock in Git. The launcher syncs the runtime
group with `--locked --no-dev --inexact` to preserve developer tools.
CI syncs the full graph into a clean environment. It also checks a fresh
runtime installation with only cached downloads.

To update a package, change its pin if it is direct, then run
`uv lock --upgrade-package NAME`. Inspect the lock diff for unrelated
changes. Run `uv sync --locked` in a dedicated development environment
and run the checks below. Commit the manifest and lock together. Keep
upgrades separate from feature changes. Dependabot checks the uv project
weekly and groups the YouTube packages.

`manage.py doctor` uses an offline locked export to select runtime pins
for the current interpreter. It compares installed distribution versions,
including indirect dependencies. Installation verifies artifact hashes.
Diagnostics do not fetch packages or modify the environment.

The launcher uses the Python standard library before the virtual environment
exists. Setup commands, launcher self-updates and the owner server share
the same checkout lock. On interruption the launcher stops the active
setup process group and waits for its direct child before exiting.
An unchanged launch needs only the built UI. If you add a Vite input outside
`web/`, include it in `prepare_ui` alongside the package manifests and Vite
config. The launcher records input and output hashes in `.venv/ui-build`
only after a successful build. Remove this file to force a rebuild.
Resolve the last explicit `--database` argument before changing directories.
Use the trusted directory walk shared with database setup. Pin its target in
the launcher environment, remembered preferences and re-exec arguments,
including repeated options. Do not resolve the original alias again.
Translate a no-argument menu selection into the same flags as a CLI launch.
Skip the menu when continuing a self-update, even if only --update was passed.
Launcher tests use local Git repositories and need no GitHub access.

`--chatgpt` keeps the launcher alive to supervise two process groups. Owner exit stops the tunnel.
Give the tunnel client 60 seconds without a healthy check. Extend that window
for a scheduled retry or active poll through its deadline plus five seconds.
Use the client's observation time for idle and backpressured states.
If the client omits it, use the last successful poll with zero failures.
Keep the first monotonic deadline for each unchanged observation, even
across missed probes and clock adjustments. A frozen health response
must never advance the watchdog. Display the actual
last successful poll time.
Restart exited or stalled tunnels with capped backoff and keep the UI running.
Stop the tunnel first. Signal the owner
with SIGTERM and hold the checkout lock until the owner has joined its
worker and exited. The short cancellation deadline for setup commands
and the tunnel would interrupt cleanup of separately supervised lookups.
After the first shutdown signal, ignore repeated interrupts during cleanup.
The tunnel uses explicit flags in the checkout root and starts only
`agents.py`. Pass the selected path to every child. Use `YT_RECS_DB` for a
new explicit or default path during setup. Use `_YT_RECS_SAVED_DB` for a remembered
or already existing path and for every path after diagnostics. These paths must already exist,
including on launcher restart and tunnel retry. Never recreate their directories
or files during initialization. Pass the runtime key and
proxy and CA settings to the tunnel client's doctor and run commands.
Strip them before executing the stdio agent.
Reuse a valid saved tunnel ID. Key storage requires a separate confirmation
after the local check. Scope keyring entries to the tunnel ID and keep the
application identifier stable across display name changes. Pass the key
to the system helper via standard input. Never log helper output or place
keys in arguments, files, preferences or backups. Use a hidden prompt when
the keyring is unavailable. Check matching paths across all collections
with busctl before using secret-tool. Confirm removal across locked and
unlocked collections. Tests must isolate the user's actual keyring.
Keep profile, endpoint
and MCP target overrides out of the tunnel environment.
Keep config and downloads outside tracked files. Never connect a tunnel
to the owner port. The tunnel's local readiness probe alone does not prove
OpenAI accepted a poll. Even a successful poll needs a real tool call to
confirm plugin access. Tests use fixture archives, simulated health responses
and real process groups. Use a dedicated private tunnel and disposable
library for live verification as described in the README.

Use `ChoiceButtons.vue` for a single choice among fixed values. Keep
numeric group IDs and page sizes typed. Buttons inside a form must not
submit it until the owner chooses the submit action. Grid and list views
share `LibraryItem.vue`. Use `MediaCover.vue` and the authenticated thumbnail
directive for images. Never send the browser directly to a thumbnail URL.
Import only the Lucide icons each component needs.

## Media and recommendations

`media.py` defines the classification shared by owners, agents and archives.
The UI groups types in `web/media.js`. Store `media_type`, `creator` and
`release_year` on the item. `kind` selects the transport. For a title-only
work store a unique normalized key from type, title, creator, year and any identity qualifiers.
Use `media.work_key` on insert, edit, import and candidate lookup. For missing
fields use the matched year, film director or TV series creator.
Keep the original fields for display and editing. If an incoming match
conflicts with the saved entry, reject the insert or archive merge before
changing feedback. A known URL or a matching
manual identity must never let an agent overwrite the owner's feedback.
`watched` is the stored completion status across formats.

Use the channel ID for YouTube identity when available. Keep the uploader
separate from the work credit. `catalog.WORK_CREDIT` prefers the explicit
creator and falls back to the matched film director or TV series creator.
Use it for screen bylines and exclusion checks before ranking. Keep the
original creator field for editing and archive round trips. For non-YouTube
identity, prefer the work credit, then the corrected or fetched author,
then channel hints. Use the same identity in profiles, filters and taste reports.
Apply exclusions to all submitted channel hints as well as creator credits.
Use `catalog.BLOCKED_VIDEO` before paging and ranking. Match only YouTube
channel IDs, including the original channel hint. The owner can inspect
hidden entries with `blocked=true`. Keep exact lookups, duplicates and
exports independent of visibility.
Use the server's `site_blocked` flag for the site shortcut. It checks all
site exclusions with `catalog.site_matches`, even when the first matching
rule in `excluded` describes a different reason.
Check publisher names and IDs for batch limits and cooldowns without using
page publisher IDs as author identities. Only video media use title and
live-status heuristics for feedback formats.

Keep agent-submitted web pages out of automatic retrieval. Only an explicit
owner refresh may request them. Title-only works have no metadata jobs.
Mixed batches use the same transaction, policy, evidence and session logic
as YouTube batches. Recommendation evidence and target type are independent.
Topic counts come from liked or favorite entries and include items outside the sample.

## SQLite invariants

`library.prepare_database` creates a private file exclusively before SQLite
opens it. On POSIX it checks the directory chain from the root, resolves
trusted directory links and retains the checked path for later connections.
Only the current user and root may own path components. Reject shared write
access except on sticky ancestors with protected children. The immediate
directory must belong to the current user and exclude shared writes. Check
existing database and sidecar files before opening. Use SQLite URI mode `rw`
for subsequent connections so they cannot recreate a missing file with
default permissions.

The schema supports `in_progress` to the review status
constraint and `items.screen` for an optional JSON film or TV match. The
owner-only `/screen/search` endpoint sends an explicit title query outside
any transaction. Keep the response a draft until owner save, validate type
and provider on writes and archive imports, and keep it separate from link
refreshes. The FTS projection indexes both. Type changes clear stale matches.
Vue Router uses hash history so bookmarks work without server rewrites.
Keep credentials and search terms out of route parameters and history state.
The list stays in the shared library composable while the detail route is
mounted. Only allowlisted browse fields go into tab session storage on
pagehide. Text filters require explicit opt-in. Never save checked IDs,
edit versions or editor drafts. Restore the scroll offset after the matching
window renders. Owner GET /items/{item_id} reads a single card and its queue
membership in one snapshot, independent of active list filters. Use the
same editors and version checks for detail and card actions.

The owner page hash selects the media scope for both paging and rating counts.
Media navigation preserves all other active filters, search and sort; an actual
scope change resets the result window, selection and active saved-view identity.
Source-specific broadcast and transcript constraints remain usable across types
with linked sources. Show a persistent control for reviewing or clearing them.
Explicit saved views and shortcuts still replace the filter specification.
Media-specific labels in the owner UI use the same `channel` filter,
`Channel` sort and `watched` status across scopes. Keep credit resolution in
`catalog.channel_field`. Language suggestions use browser display names
and commit a code on selection. Free text remains available for provider
values. This does not change caption retrieval or server matching.
Card tag browsing uses the same scoped shortcut as Organize; the separate
remove action changes the tag membership. New owner saves default to
unrated, which never overwrites an existing rating. Single and bulk recycling
use the shared owner bulk operation. Return the exact committed recycle ID
from the same transaction, and undo that record only; never infer it from
the latest recycle entry. Clear the immediate undo state on session reset
and archive replacement.

Book matches use the optional `identity.book` snapshot. Keep the display
data out of `qualifier()`. Bind its work, edition and ISBN to the shared
identity before checking claims. Editions can share a work ID. The snapshot
uses the existing identity JSON, search triggers, revision and portable
record. Include book text in similarity projections and use the first author
as a fallback work credit. MCP contract 4 advertises BookMatch, PaperMatch and MusicMatch. It returns
the same capability data in structured and compact JSON forms.

The library contains rated music as well as commentary. Keep music
matching explicit. Never reclassify existing items by title. Use the
MusicBrainz entity and ID as one work claim. A recording is independent
of its appearances on releases. A release track claims only its own ID.
Its recording, release, release group and artists are references. The
same rule separates a release from its group. Keep display data out of
work keys and persist it in `identity.music` in the existing JSON column.
The unit filter shares the owner and MCP predicates. Preserve its selection
when moving between pages and suspend it on other media types.

Mount `/music/search` and `/music/tracks` on the owner app only. Use
[MusicBrainz search](https://musicbrainz.org/doc/MusicBrainz_API/Search)
with quoted fields, up to 100 pages of ten results, and one release lookup
for up to 100 tracks. Share a catalog queue, application User-Agent and
1.05 second minimum interval across both routes. Back off for one minute
on 429 or 503. See the [rate policy](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting).
Use fixtures for tests. Do not scrape MusicBrainz or Cover Art Archive pages.

Start [artwork requests](https://musicbrainz.org/doc/Cover_Art_Archive/API)
at coverartarchive.org using the saved release or release group and
`front-250`. Only allow the corresponding small JPEG paths on approved
Internet Archive hosts over HTTPS. A group can select a member release.
Keep the selected release ID stable for all further hops. Serialize
artwork fetches, recheck owner settings after waiting and before following
redirects, and share the book thumbnail cache, size and deadline limits.

Store the optional `identity.paper` snapshot in the same JSON column.
Bind the DOI before checking claims. Exclude snapshot text from work keys.
Keep publication date precision. Date filters test overlap with the known
year or month. Sort by the start of that period. Keep source metadata
separate and leave DOI resolver pages out of automatic retrieval.

Mount `/papers/search` only on the owner app. Send a normalized DOI to
`https://api.crossref.org/works/{doi}` or request up to eight works with
`query.bibliographic` and/or `query.author`. Check the returned DOI.
Only offer `resource.primary.URL` as an optional publisher source. Never
follow result links or infer rights. Discard abstracts unless the owner
opts in for that DOI. Include the opt-in in the cache key. Convert JATS
to plain text before use. Keep abstracts out of compact agent results.
Use the catalog limits below per provider. Pause new Crossref calls for
60 seconds after HTTP 429. Check the [public access limits](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/)
before changing this policy.

Mount `/books/search` and `/books/editions` only on the owner app. Use
[Search](https://openlibrary.org/dev/docs/api/search) for up to ten works or
three ISBN candidates. Verify each ISBN against a specific
[edition](https://openlibrary.org/dev/docs/api/books). Never assign a
work-wide ISBN list to an edition. Browse up to 100 pages of ten editions.
Serialize calls at least 1.05 seconds apart with the shared provider client
(15 seconds total including queue time, six seconds per HTTP operation,
6,000,000 decoded bytes per response, no redirects). Cache 32 results per
owner process for ten minutes. Do not log search terms or send owner keys.
Use the automatic thumbnail gate for medium JPEGs from covers.openlibrary.org
by positive numeric cover ID. Keep at most 32 covers in memory for ten
minutes. Recheck eligibility even on cache hits. The same five-second and
512 KiB limits apply to other thumbnails. Use fixtures for provider tests.

Screen extensions use the existing JSON column. The optional fields do not
require a schema change. `ScreenMatch` is the agent input contract. Only
`ScreenDetails` includes watched episodes. Keep TMDB movie and TV IDs in
separate namespaces. Preserve watched pairs on same-ID refresh. Reject agent
changes that would discard progress. List responses summarize progress.

`web/episodeProgress.js` plans additions from saved counts or explicitly loaded
season data. Never fill holes in a loaded season from counts. Require confirmation
for numbers without air dates from the provider. The owner-only bulk route takes
the previewed pairs, provider, series ID and edit version. Validate and add them
in one transaction. Episode undo compares the series identity, status and watched
pairs and restores only status and progress. Keep unrelated metadata and feedback.
Only a pending show advances to in progress. Completion stays manual.

`tmdb.py` uses a new bounded client per request. The TMDB read token uses
separate Secret Service attributes and only goes in the authorization header
to api.themoviedb.org. Never reuse the client for artwork or another service.
Keep provider requests out of MCP operations. The credits mark in
`web/tmdb.svg` is the monochrome [TMDB logo from Simple Icons](https://github.com/simple-icons/simple-icons/blob/develop/icons/themoviedatabase.svg).
The [TMDB attribution rules](https://developer.themoviedb.org/docs/faq)
apply to the mark and API use.

Bump schema.version in the same commit as any incompatible schema change.
The launcher compares this contract before updating and verifies the existing
schema, SQLite integrity and foreign keys in a consistent private snapshot.
Checkouts that share a library lock its backup directory from snapshot
creation through verification, publication and pruning. Keep this lock
separate from the checkout lock and from the preferences directory lock.
Reserve `.yt-recs-stage.sqlite3` and its SQLite sidecars in the private
backup directory. Clean them under that lock on exit and before each copy
so an interrupted backup cannot accumulate files or dirty the checkout.
Manual owner backups use a separate private directory and a nonblocking
directory lock. POST /backups publishes only checked snapshots. GET /backups
lists manual copies and POST /backups/{name}/preview accepts only a listed
name. No HTTP route replaces SQLite. The CLI and preview share the same
temporary cleanup and validation in manage.staged_restore. Keep actual
restore offline and require --replace. POST /import/preview runs portable
replacement against a disposable library using the existing import limits.
The UI submits the same contents after confirmation. The import transaction
validates those contents again before commit.

Initialize the history index on new and existing current-format libraries.
Keep the schema check read-only.
Schema definitions live in `library.initialize` and `catalog.install`. Use SQLite
with JSON functions and FTS5. Every application connection enables foreign
keys. Development databases have no migration path. Keep existing files
intact and use a new path after incompatible changes. Before the first
stable release, introduce explicit schema versions and tested migrations.

| Table or projection | Invariants |
| --- | --- |
| items | Autoincrement ID. Unique 11-character YouTube ID or unique normalized page URL. Rating may be null. Review status is independent. UTC creation time and ID break date ties. Agent and reason record provenance. |
| recommendation_sessions | One header per nonempty agent batch of up to 25 videos. Only new items get a session ID. The final deletion removes the header. Portable imports assign fresh IDs and skip duplicate picks without moving them. |
| taste | One explicit profile. A matching revision is required on owner saves. Archive replacement advances the revision and restores the saved profile or defaults. |
| topics, memberships | Group names are unique under SQLite NOCASE. Each item and group pair is unique. Cascading deletes remove memberships. Deleting a group preserves its items. |
| item_tags | One normalized, case-folded key per item. Store display spelling and source. Delete with the item. |
| rules | Unique kind and canonical key. Video IDs and recognized YouTube channel IDs preserve case. Names and topics use Unicode normalization and case folding. Only channels support prefer and avoid. Site rules store the normalized host and cover its subdomains. |
| settings, runtime | Single rows. Settings store privacy and intervals. Runtime stores the worker claim, expiry, epoch and separate metadata and overview change counters. |
| credentials, history | Store only named key digests. History records identity, operation, outcome and time independently of credential lifetime. |
| documents, library_fts | A view projects searchable fields. Triggers replace FTS rows on relevant item or tag changes. Row IDs match item IDs. |

Schema media-recs-core-32 adds items.finished, the calendar day on which the
owner completed an item. It is null for other statuses and for completions with
an unknown date, and a CHECK enforces both rules and the ISO format. Change a
status only through `catalog.set_status`, which sets the date once and clears it
with the status. Never derive a missing date from other timestamps. Status undo
restores both values together. Earlier archives import with unknown dates. One
column keeps the latest completion. Repeat viewings would need a separate log.

Schema media-recs-core-31 added items.identity and work_claims. Store sparse
validated JSON. Normalize ISBN-10 to ISBN-13, lowercase DOI strings and bind
direct provider links in work_identity.prepare. Use the same prepared values
before deriving a manual key, checking candidates or writing an archive.
A normalized web URL, MusicBrainz entity ID, ISBN, Open Library edition ID or DOI belongs to one
item. Claim an Open Library work ID only for an unqualified work. Keep the
existing screen provider namespaces and IMDb matches for recommendation
checks. Owners can keep independent sources for the same screen match.
Never equate titles across linked works by fuzzy matching.

Register work_claims_json on each writing connection. Triggers rebuild the
claims for inserts, restores and changes to identity or url. Deletion
cascades. Keep metadata and corrections independent. Primary selection
affects navigation only. Preserve the original url or youtube_id as the
lookup target. Use the shared exclusion check for alternate sites.

Merge requires the digest of both reviewed snapshots. Recompute the plan
in one write transaction and keep both snapshots in a merge receipt until
owner undo or purge. Undo checks fields and relationships before releasing
claims and restoring the second record. Never discard a recommendation or
a referenced evidence item. Check likes and favorites in live evidence
and all recoverable deletion records during both review and confirmation.
Compare structured fields as decoded values. Keep raw snapshots for stale
review checks and undo. Merge receipts are local to full backups.

Schema media-recs-core-30 added discovery.maintenance and discovery.wake_at.
The maintenance state records the owner's choice even if the library has
no vectors. The deadline is a Unix timestamp for the next retry or the
expiry of the current worker claim. Preserve both in full backups.

Schema media-recs-core-29 added items.progress. Store JSON null or a validated
`media.WorkProgress` object. It belongs to one saved item. The edition field
labels the book edition or course version for that position. It does not
participate in duplicate detection or create a separate work identifier.
Keep canonical edition and course relationships in the scope of #47 and #53.
Reading uses current page or percent. Courses use completed lesson or module
counts or percent. Counts are whole numbers between 0 and 1,000,000. A known
total must be positive and at least the position. Percent is 0 through 100
with no separate total. Validate the unit against the saved media type on
writes and against the classified type on archive imports.

Only the owner can PUT /items/{id}/progress. Require media type and edit version.
JSON null resets progress. Only positive entries advance pending items. Reset
and completion stay independent. Guard work identity in write_details for owner
edits, agent edits and agent undo. Require reset before switching works or
version labels. Capture identity, status and progress for conflict checks.
Undo writes only status and progress. Include progress in edit and overview
triggers, Continue, MCP list_saved and get_item, and JSON and CSV archives.
Keep it out of search, taste signals, metadata refresh and agent writes.

Schema media-recs-core-28 added the independent items.favorite flag and
evidence.favorites. The owner bulk action sets or clears the flag with the
normal transaction, version and undo checks. Include favorite in the edit
and overview triggers. Keep both rating and completion independent. Store
favorite references separately from likes at recommendation time. Omit
hidden references on read. Count the flags separately from rating outcomes.
Portable JSON and CSV carry the boolean and profile overrides. Only full
SQLite snapshots include recommendation evidence.

Resolve taste settings per field in taste.effective_profile using the target
media type and normalized topic tags. Apply media, topic and combined matches
in that order. Later equal matches win. Reject duplicate scopes. Keep the
global profile and unselected scopes unchanged. Use the same resolver for
candidate evidence and context. Source filters only select examples.

Feedback labels belong to the owner. Save them with the comment in a single
item edit. Omitted labels leave existing choices intact. An empty list clears
them. Include them in both search paths, archive records and MCP examples.
Read recommendation context in one transaction and label global fallback.
Keep recent agent picks separate from feedback.

Fetched JSON and owner corrections stay separate. Corrections take precedence.
Owner pages include `defaults` only for keys with corrections, so the editor
can reset them without an extra lookup. Keep this out of MCP samples and
archives. When extending the yt-dlp projection, check the archive field
types, owner display and compact MCP output. Only explicit input belongs in
the correction payload. The original edit version stays with the open form.
A failed fetch preserves the last good metadata. A transcript is fetched only
on explicit request. Queue times are epoch seconds. Zero means initially due
and -1 is a manual request that can run while automatic requests are off.
Restoring a portable archive can resume manual work. Ordinary imports clear
that marker.

HTTP 429 and YouTube's bot check pause the whole source: youtube.com, or the
host of a saved page. There is no separate table. A pause is a failed row with
`metadata.RATE_LIMITED` and a future `next_refresh`, so it survives a restart.
It starts at one hour and doubles up to one day until the source answers again.
Skip a paused source when claiming work, including manual requests, and leave
its other rows queued. Keep the retry setting away from these deadlines.
Requesting the limited entry again or retrying all failures ends the pause.

## Transaction and request rules

- Use `Library.transaction()` for multi-step writes. It starts BEGIN IMMEDIATE.
  Nested library calls share its connection in the current context. Let errors
  propagate so the outer scope rolls back. Use `transaction(write=False)` for
  a read snapshot. A standalone `connect()` commits a successful single write.
  Do not pass an active connection to a background thread.
- For ordinary owner imports, validate the same source and corrections at
  review and commit. Preview in a read snapshot. Fetch playlists before
  review and reuse the returned rows. Recompute matches and the review
  digest under the write lock before applying the selection. The digest
  detects stale results. Always validate row eligibility independently.
  Keep selected session members and their headers together. Archive
  replacement uses its own temporary validation and confirmation path.
- Agent mutations and their success history commit together. Read and failure
  logging are best effort. A duplicate recommendation leaves existing data
  untouched. Keep destructive operations on the owner listener.
- A worker claims one item for 90 seconds, then releases the transaction before
  fetching. The 25-second article and 40-second video subprocess limits fit
  inside the claim. A new claim or archive restore changes the epoch. A manual
  requeue changes the item revision. Late results must match both. Shutdown
  signals the worker and joins it. On POSIX a timeout kills the subprocess
  group. Pausing prevents new automatic work and thumbnail requests.
- Thumbnail downloads use an async HTTP client closed at owner shutdown.
  Acquire a slot before checking the saved setting and validated artwork path or video ID. Close the
  database connection before HTTP. Keep the queue and stream under one
  deadline. Return 503 on transient failure and 204 for ineligible images.
- A page preview address comes from the page or an archive, so treat it as
  untrusted. Resolve and check every hop in `thumbnails.py`, connect to the
  checked address and keep the hostname for Host and TLS. Use a separate client
  per image to avoid keeping cookies. Never allow SVG or send the browser there.
  Previews have their own slots on the server and in `web/thumbnail.js`, because
  dead sites would otherwise hold up the provider covers.
- The UI sends the item edit version for rating, status, comment with feedback labels, details,
  deletion and selected rows. A mismatch rejects the entire edit. Refresh and
  review the new values before resubmitting. Additive tags and memberships
  use unique keys. Explicit imports follow the replacement rules in README.
- GET /library returns a page and overview. GET /page returns the filtered
  window without history or management lists. Both clamp page numbers and
  cap the total response at 100 links. A span of 1–3 consecutive pages
  supports refreshing the entire scroll window in one snapshot.
- Infinite scroll loads one adjacent batch of 24 links via GET /page.
  Retain up to three batches. Never append across different totals, metadata
  or overview versions. Read a fresh window via GET /library on a mismatch.
  Keep the first visible surviving card in position and retain selected
  IDs and their original versions independently of mounted rows.
- Hide old rows and
  block page selection and bulk actions until the response matches the
  requested group, filters, page, size and sort order. If the query changes
  during a post-save refresh, discard the old response and read the latest
  view once the write ends. Only a matching response may adjust the page
  number. Never repeat the write. Owner search and list_saved
  share catalog.matches_search. It keeps literal substring, punctuation and URL
  matching within one field, and otherwise needs every word at the start of a
  word in any field. It folds accents, đ, ł and ø. Saved captions stay out,
  because they have an explicit filter. search_library uses FTS5 prefix
  matching and includes captions.
  Unrated leaves out dismissed items for the owner only. An explicit status
  filter and MCP filters keep them.
  Capture, import review and single additions share catalog.title_key and
  catalog.SAVED_TITLE to suggest duplicates. The owner form sends
  separate_from with the reviewed IDs, and the server compares them in the
  save transaction. A different list rolls the addition back.
  Use catalog.criteria for shared duration, language, broadcast and caption
  filters. Apply owner corrections before filtering and limit hydration to
  matching rows. Only an explicit transcript filter scans saved caption text.
- GET /queue returns status without links. Poll every five seconds while work
  is active or due, and every 60 seconds while idle, including when automatic
  requests are paused. A changed metadata counter triggers a page read.
  Transactional overview counters cover item edits, groups, tags, rules,
  credentials and history, including changes from MCP or another process.
  A changed overview counter in a queue or page response requires a current
  GET /library before applying new rows. Transient failures back off to
  60 seconds. Retry reads only. A BroadcastChannel signals other open owner
  tabs after changes. Keep the overview marked stale across cancelled reads
  or rejected edits until a current GET /library succeeds. Startup keys stay in
  per-tab session storage.
- `web/dropMenu.js` closes floating menus on Escape, an outside click or lost
  focus, and keeps them inside the window. Use it for every `details` element
  whose content floats, including **More actions** in list rows.
- `web/focus.js` remembers the focused control when a write or an item reload
  makes the page inert, then returns to it. If its card left the view, focus
  moves to the card now in that position. After the owner's own write, the page
  scrolls to that card, or to a visible control that the write moved. An item
  reload never scrolls. Route new blocking states through it.
- Closing an editor compares the draft with its initial values and asks before
  discarding changes. Successful saves, lock and a new owner key never ask.
- Adding items never changes the owner's filters. `POST /items/hidden` checks
  the new IDs against the current view, so the notice can offer to open them.
- A change of owner key ends the previous session. Abort its requests,
  stop polling, clear pending selections and drafts, and discard the cached
  page and overview. Route downloads through the same session API. Capture
  it before asynchronous file reads so imports cannot switch credentials.
  Ignore stale responses, including late authentication failures.
- Random sorting hashes the item ID with the owner's seed, so pages neither
  repeat nor skip items. Saved views keep the seed. There is no "recently
  changed" order because items do not store a modification time.
- Publication sorting uses SQLite timestamp parsing, with date-only values at
  midnight UTC, unknown or unparseable values last and ID as a stable tie-breaker.

## Candidate checks

Preview and insertion use the same group validation, canonical video IDs,
topic normalization and exclusion logic. A preview has no reservation.
Only earlier eligible items count toward in-batch duplicates. Always check
the save result again. Tag counts describe label use only.

## Extending and verifying

Add domain rules to the shared operation before wiring a route or tool.
Keep query values parameterized and sorting expressions allowlisted. Add
indexed fields to the documents view and relevant triggers together.
Test update, removal and restoration. For a new owner control, keep draft
state in the component, submit through the shared request lifecycle and
cover success, stale data and errors.

```sh
uv lock --check --offline
uv sync --locked --check --offline
uv pip check --python .venv/bin/python
ruff check .
ruff format --check .
npm run lint
npm run build
python manage.py doctor
python -m unittest -v
npm test
npx playwright install --with-deps chromium firefox
npm run browser
```

Python tests use temporary SQLite files. Vitest mounts Vue components and
controls request timing. Playwright starts a disposable FastAPI instance on
127.0.0.1:18793 (Chromium) and 127.0.0.1:18794 (Firefox), with separate
temporary libraries and automatic requests off. The chromium-dark project on
127.0.0.1:18795 repeats the accessibility and feedback files in the dark theme.
Rebuild before browser tests.
Chromium runs the full suite; Firefox runs the owner, media, archive/import,
TMDB, companion and accessibility regression files. Run either project
with `npm run browser -- --project=chromium` or `--project=firefox`.
Both projects audit representative login, library, selection, filters,
editor, tag suggestions, status and narrow-screen states with axe-core.
The axe checks use WCAG 2.0–2.2 A/AA and best-practice rules, without
rule exclusions; reduced motion avoids scanning in-progress reveal animations.
The keyboard and target-size assertions are separate from axe.
These automated checks do not prove WCAG conformance or screen reader behavior.
The capture popup tests simulate activeTab, storage and the extension origin
on both engines. A separate Linux Chromium test loads the built extension
and checks storage and loopback requests from the real extension origin.
It requires full Playwright Chromium in addition to the headless shell.
The YouTube companion uses local fixtures with simulated userscript APIs,
not a live YouTube or userscript-manager integration.
Use `npx prettier --write web browser *.config.js` and `ruff format .` to
format changes. For backup and offline recovery see the README. Do not
restore snapshots while any owner or MCP process is running.

Organizer storage is created only in fresh databases.
The independent saved_views, watch_later and recycle tables store owner state.
They invalidate the overview on writes. Item deletion cascades to queue entries.
Agent edits and recycling require the item edit version and commit with
the audit record. Keep item deletions out of undo history rotation. Only the
owner can restore or purge them. Each agent deletion captures one item.
Compare its saved URL, YouTube ID, screen identities and title-only work key
during candidate preview and save. Use the same matching rules as active items.
Keep undo histories for agent edits and
other owner actions separate. Page through the combined history 50 at a time.
When undoing a group deletion, restore surviving IDs only. Require the
owner to restore recoverable members first, including items held in merge
receipts. A new item with the same URL cannot inherit the old membership.
The recycle record and original mutation share a transaction. Restore uses
schema-derived field lists and checks current values before reverting edits.
Tag and membership records contain only changed keys. Compare surviving
shortcuts before undo. Keep the active shortcut's tag rules in sync with
the overview until the owner edits the filters.
Reject earlier schemas on open and restore. reports.py shares bounded
report queries between owner routes and the audited MCP tools.

Discovery adds private discovery settings, per-item evidence and embeddings.
Each embedding owns up to 96 sparse rows in embedding_weights. Index their
context coordinates to score only overlapping vectors in SQLite. Erasing
an embedding cascades to its weights. SQLite snapshots preserve these. Portable archives omit the auxiliary tables.
Only the owner app starts the similarity worker. It checks for pending work
every second. POST /similarity builds directly. The UI uses
POST /similarity?background=true so it can disable indexing during a build.
The owner queue exposes pending work for faster polling. MCP and owner reads
never start a build. The automatic metadata setting is independent.

Use the same indexed content in triggers and reads. Include effective credits
from catalog.channel_field, saved and corrected titles, screen titles and
genres, book and paper author names, the first 1600 characters of each
description and overview, and normalized item tags. Project each author
list as a single text field so the same 160-token limit applies. When an
update trigger changes, invalidate enabled indexes in the same transaction.
Ignore unrelated edits such as episode progress.
Apply live exclusion rules before limiting results. Keep recommendation
evidence, private feedback and user taste out of the term index.

Each relevant edit moves the next automatic attempt two seconds forward
from the edit time. Keep any later failure retry deadline across the whole
burst. Explicit rebuilds bypass the wait. Claim work under BEGIN IMMEDIATE.
Advance the generation when claiming work, changing the corpus or disabling
the index. A worker renews its 60-second claim while processing batches.
Retry failures after 30 seconds. Leave interrupted work pending at shutdown.
Use an unnamed SQLite database for temporary word occurrences. Process up
to 64 documents per batch. Ignore terms shared by more than 96 documents.
Encode outside the library transaction. Replace each batch under a generation
check. Keep indexed NULL until the final check publishes the complete result.
Never serve partial vectors. Disabling or replacing the library invalidates
the claim and erases vectors and weights in the same transaction.
