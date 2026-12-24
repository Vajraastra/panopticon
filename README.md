# Panopticon

A modular desktop toolkit for image collection curation — built for dataset preparation for diffusion model training, but equally useful for maintaining and editing any large image library.

Panopticon is not a single tool. It is a **visual orchestration framework**: a dashboard from which you launch specialized modules, each focused on one task, each independent from the others.

---

## Modules

| Module | What it does |
|---|---|
| **Cherry-DL** | Downloader for artist collections from Patreon, Pixiv, and Pawchive. Create a project from a URL, queue several artists, and watch progress per worker while it syncs incrementally. Kemono is retired. Builds the raw library the other modules curate. |
| **Librarian** | Central library manager. Scans folders, builds an indexed collection, provides thumbnails and lazy loading for large sets. |
| **Gallery** | Visual browser for your collection. Paginates and displays images with filtering and sorting. |
| **Character Recognizer** | Identifies and tags characters within a set using face recognition (ArcFace + YuNet) with landmark alignment. Supports real photos, 3D renders, and illustration/anime. |
| **Smart Cropper** | Interactively crops received images to target aspect ratios. Supports standard dataset ratios, monitor formats, and mobile sizes. |
| **Duplicate Finder** | Reviews exact SHA-256 duplicates with curation priority and recoverable retirement; visual similarity stays review-only. |
| **Format Scanner** | Analyzes the distribution of image formats across a collection for statistical review. |
| **Image Optimizer** | Compresses and re-encodes images in batch. Supports AVIF, PNG (via oxipng), and standard formats. |
| **Watermarker** | Adds a watermark or logo to one image at a time, with configurable position, opacity, and scale. Deliberately removes embedded generation metadata from public output files. |
| **Metadata Hub** | Inspect and edit embedded metadata (EXIF, tags, captions) across your collection. |
| **Dataset Tagger** | Auto-captions image folders with a local or online vision LLM plus a WD tagger, producing kohya-style `.txt` sidecars for training datasets (booru tags and natural language, per-model templates). |
| **Pickler** | Manual culling with verified image/caption transfers: moves preserve curated IDs, explicit copies inherit initial curation independently, and guarded undo preserves changed files. |

---

## Architecture

Panopticon is built on three design principles:

- **Atomic modules** — each module does one thing well and can be dropped into the system by placing a folder in `/modules`. The core discovers it automatically.
- **No inter-module coupling** — modules never import each other. All communication goes through a central `EventBus`.
- **Non-blocking UI** — all heavy processing (AI inference, batch operations) runs in background `QThread` workers. The UI never freezes.

Current Panopticon processes share one writer owner per central library. A second
instance refuses to open that database before migration; read-only tools can still
compare or export. The persistent `<database>.panopticon-writer.guard` stays beside
the database. Close the owner before running a tool that needs its own writer.
This protection coordinates current versions; older instances or direct SQLite tools
require separate coordination. Hard link aliases of the database require manual review.


After participating producers finish, dashboard shutdown requests the central
database writer to close admission and drain accepted commands. The window keeps
the Qt event loop alive until the writer has closed its connection and released
ownership; it does not wait for the writer on the GUI thread, even with a full
command queue. Pending cancelled commands are skipped and failed transactions
resolve their futures. Blocking `close()` remains available for CLI/tests.
All 12 active modules participate in shutdown readiness. The dashboard first
requests cancellation and waits for their retained work and the native thread
registry, then drains the Cherry ingestor and central writer. Accepted publication
or database work finishes before its services close. Closing a module window only
hides it; close the dashboard to exit. Native codec, network or inference work can
delay exit until it returns; shutdown never force-terminates it.

Gallery closes its viewers/readers and rejects new inputs during shutdown. It
waits for actual reader completion and its own thumbnail pool; queued thumbnails
are cleared without touching other tools' pools. A decode already in progress
finishes in its worker. Optimizer also reports native worker readiness, including
accepted derivative registration and receipt confirmation after cancellation.
Format Scanner counts files as a stream, supports cooperative cancellation and
always emits a terminal result. Interrupted or failed scans are not presented as
complete reports. Closing keeps its worker retained until native completion.
Cherry also cancels an active bridge job when the queue has no current job;
dashboard exit requests this cancellation before draining the owned runtime.
Hiding/reopening the module window keeps its session and download running.
Cherry now cancels its active download/maintenance through their existing
cooperative cleanup and closes runtime admission without waiting on the GUI.
Actual admitted tasks finish before the loop, async generators and executor close;
a cancelled Future alone does not establish completion. Already accepted short
queries/mutations drain. The runtime stays retained until native completion and
cannot restart through late callbacks. A timeout in the blocking compatibility
API reports unfinished work and keeps ownership; it never terminates the thread.
Dataset Tagger retains discovery, connection, model download, caption, detection,
tag database and refinement workers until native completion. Its auxiliary editors
also defer close, accept/reject and Escape while workers finish; late results cannot
apply edits or reopen output folders during shutdown. Caption review saves its
current edit once on close, as before. Grid replacement cancels stale thumbnails
without GUI waits, retaining at most one decoder and the latest pending set.
Requests or inference already in progress finish in their worker; no force kill.
Refinement proposals belong to the captured image/text/architecture, and changing
that context discards the proposal. Auxiliary copy-version/curation/recovery dialogs also defer close, accept/reject
and Escape until their native readers finish. Librarian includes its own and its
dialogs' readers in shutdown readiness, so admitted copy/curation actions finish
before the central writer closes. Recognizer waits for its Native reader and
recognition workers before closing profile admission, then waits for accepted
profile work and SQLite cleanup. Profile blocking joins remain CLI/test teardown.
Native reader startup failures deliver a terminal error instead of leaving busy
controls stranded.
Active QThreads now register before start and retain their owners until a
nonblocking `wait(0)` succeeds, including deferred Qt/native cleanup after
`finished`. Dashboard checks this registry before closing Native, even when an
older result handler cleared its worker field. A requested `deleteLater` is
deferred while cleanup runs and completed on the creator thread only after join;
no GUI join or thread termination. Tagger's direct-close scopes and Cherry's
stopped notification also wait for the final join. Qt documents this distinction:
https://doc.qt.io/qt-6.8/qthread.html#isRunning
 Remaining module error/admission paths and live usage remain
under audit.

Cropper and Image Optimizer can preserve embedded generation
metadata in their outputs through the shared metadata layer. Watermarker deliberately
removes it for public distribution. Central curation and `.txt` captions remain
separate; exporting metadata does not merge native copy identities.

---

## Requirements

- **Windows 10/11** — the primary, tested target. Linux support is best-effort.
- Python 3.13 — downloaded and managed automatically by [`uv`](https://astral.sh/uv); no system Python required.
- PySide6 (installed from `requirements.txt`).
- GPU recommended for AI modules (YOLOv8 auto-bbox, WD tagger, face recognition).

## Running

Panopticon ships a self-contained, portable environment driven by `uv`.

**Windows (recommended)** — just run the launcher. It installs `uv` if missing, creates/repairs the venv with the managed Python 3.13, installs dependencies, and starts the app:

```
run.bat
```

Windows setup serializes environment preparation with a project-local lock.
It validates that Python starts and matches 3.13. A damaged/incompatible `venv`
is moved to `venv.repair-<unique ID>` before creating its replacement; the old
environment remains available for manual recovery. Linked environment/cache
paths are rejected. Dependency installation uses a dedicated `.uv-launcher-cache`
and an explicit 15-minute timeout per attempt, with at most three attempts. Before
retrying, it removes orphaned `.tmp*` directories only inside that cache. Timed-out
processes and their captured children are terminated and checked before retry.
Failures pause the native batch launcher; the application starts only after setup
succeeds, and its exit status is preserved. No CUDA migration is performed.

**Linux (best-effort, untested):**

```bash
chmod +x run.sh && ./run.sh
```

**Manual, with `uv`:**

```bash
git clone https://github.com/Vajraastra/panopticon.git
cd panopticon
uv venv --python 3.13
uv pip install -r requirements.txt
uv run python main.py
```

---

## Cherry downloads and the library

Pawchive uses two workers sharing up to 4 MiB/s in normal mode. At the default
500 successful-file threshold, it can continue at up to 2 MiB/s if more than
half of its volume budget remains. Economic downloads still count; normal mode
returns at 400 live successes (or a stricter recovery margin set in Settings).
The hard rolling volume budget is 25 GiB of raw HTTP download bodies per two
hours, including failed, retried and cancelled attempts. Active responses reserve
their announced size; an attempt that does not fit waits for at least half the
volume budget to recover. Unknown HTTP sizes and chunked bodies are accepted.
If an active transfer exhausts its reserved volume, its partial is flushed to disk,
the HTTP response closes, and it waits outside progress timeouts. With capacity
restored, it continues via Range with HTTP identity checks and the producer SHA-256
when available. A server ignoring Range, changing its representation, or lacking
safe identity requires a fresh transfer. The partial is retained during the active
job; cancellation/dashboard exit still remove its temporary. Announced files larger
than the full budget retain their existing deferral. File and volume timers remain
separate. Cherry keeps Pawchive originals that are still awaiting archival in a
separate queue. The weekly check reads the post and retries an original when
Pawchive publishes a matching SHA-256. Manual checks request the file directly.
Normal cancellation keeps received bytes and releases unused reservations. An
unclean exit retains unacknowledged reservations on restart. Existing completion-only
history seeds the new traffic ledger; old failed attempts cannot be reconstructed.

Downloaded images in watched folders enter the central library even when
Librarian has not been opened. Cherry announces each completed, failed or
cancelled profile; core reads committed catalog entries and registers only
published image files. Existing IDs, curation and documented origin are retained.
Unwatched projects remain outside the library. An ingestion pass never removes
or archives files and never writes SQL to Cherry databases.

Folder work persists beside the central database in `panopticon.db.cherry-ingest.db`.
On every app start, watched folders are reconciled to recover an interrupted
notice. New notices during a pass trigger another pass. Errors keep work pending;
other readable folders continue. Shutdown cancels further observations, retains
pending work and waits for already running Native commits without joining from
the GUI. Large or ambiguous scopes require review rather than accepting a prefix.

## Cherry-DL: organize and extract archives

Select a project and click **Organize and extract ZIP/RAR** in its inspector.
This is a manual action, unavailable while downloads are running. Images stay in
the project root; other cataloged files move to `Comprimidos/`, `Proyectos/`, `Videos/`,
`Audio/`, `Documentos/` or `Otros/`. ZIP/RAR files in `Comprimidos/` are extracted and deduplicated
by SHA-256, using Cherry's existing numbering and catalog.

Maintenance preserves the central copy ID, curation and history while moving files.
Sync, merging and maintenance share a project guard. Every phase records its current
plan and confirmed moves; interrupted work requires a fresh review before resuming.
The batch script supports previews; application requires the Native service.

Sync routes new downloads to their destination without reorganizing existing files.
If a downloaded image matches a manually imported file, that original stays in place
and the verified new download receives its own catalog entry.
Download counters also reserve names still owned by offline library copies.
Contradictory catalog observations remain available for review while unaffected
files continue indexing; an observation cannot silently replace a copy's identity.

Maintenance compacts numbered files only in the project root and its immediate
routed folders. Files in `picked/`, `discarded/` and other manually managed
subfolders stay in place. Matching artist filenames there reserve their numbers
during compaction.

Maintenance keeps archive packages, their download records and `.cherry-archives/`
manifests. A later move or retirement of an extracted member does not restore it.
Duplicate copies require separate review. Keep the manifests alongside `catalog.db`.
Failed, password-protected or split archives stay
available for another manual attempt. Nested archives are available for the next
manual pass. Installation is automatic through `run.bat`; no system 7-Zip or
WinRAR is required.

## Portable curation export

In Librarian, select a folder, clear tag filters and click **Export folder curation**.
The export includes all indexed copies, offline versions and subfolders, regardless of the visible page.
Progress and errors appear beside the button. **Review folder curation** opens a
read-only comparison in pages of up to 100 copies. Select a row to see both states;
large text previews are marked incomplete. **Use exported curation** explicitly
replaces only the selected registered copy's tags, sources and rating. It requires
known identity and complete previews, verifies the current file SHA in a worker,
and rejects changes made since the displayed review. **Register and restore copy**
explicitly registers an absent path after verifying its current bytes. **Complete
identity and restore** is available only when both central hashes are unknown;
it preserves the reviewed record and rejects concurrent changes. Old paths and
other copies are retained. Unknown exported identity and incompatible shared tag
categories remain unresolved. Restart the
review if the export changes. Each page reflects the central database when read.
To export or compare from the command line:

```bat
venv\Scripts\python.exe scripts\curation_sidecar.py export --db panopticon.db --folder "G:\Collections\Artist"
venv\Scripts\python.exe scripts\curation_sidecar.py compare --db panopticon.db --folder "G:\Collections\Artist"
```

Review both states in the comparison output. Each copy includes `copy_id`, `relative_path`,
`export_id` and the fingerprint of the displayed central state. To explicitly choose its
exported curation, close the application owner and pass those reviewed values:

```bat
venv\Scripts\python.exe scripts\curation_sidecar.py apply --db panopticon.db --folder "G:\Collections\Artist" --mode restore --copy-id 1 --relative-path "image.png" --export-id "<reviewed export_id>" --expected-fingerprint "<reviewed fingerprint>"
```

Use `--mode register` only for a reviewed absent path, omitting the fingerprint. Use
`--mode adopt` only for a reviewed record with both central hashes unknown, including
its fingerprint. The mode is explicit; changes since review, unknown identity and shared
category conflicts remain unresolved. Each command verifies current bytes and applies
one copy through the central writer. `apply` requires an existing initialized library
already using WAL; it does not create, migrate or convert a database. Initialize or review
the library separately first. Comparison and recovery commands do not apply curation.

The export creates `panopticon.curation.db` alongside the folder's files, using relative
paths and cataloged hashes. Copies retain separate curation even when their hashes match.
Version 2 retains multiple versions of the same relative path and their offline status;
version 1 exports remain readable. Offline entries and paths with offline history require
review in the copy-version catalog before regular curation restoration.
Cherry's `catalog.db` and image files are preserved. The compare command reports both values
for conflicts; it does not apply changes. Hashes are cataloged identities, not a fresh check
of image bytes. Generation metadata and training captions are outside this export.

An interrupted export can leave a lock and temporary files. Inspect them, review the
reported file list, then quarantine that exact state using its returned fingerprint:

```bat
venv\Scripts\python.exe scripts\curation_sidecar.py inspect-recovery --folder "G:\Collections\Artist"
venv\Scripts\python.exe scripts\curation_sidecar.py quarantine-recovery --folder "G:\Collections\Artist" --expected-fingerprint "<fingerprint from inspection>"
```

Quarantine keeps the interrupted files and a recovery plan in a new folder. It preserves
the published sidecar, central database, Cherry catalogs and images. An active export
blocks recovery immediately. The persistent `.panopticon.curation.db.guard` is normal;
keep it with the folder. Recovery recognizes only current export manifests and matching
file identities. Legacy empty locks, unclaimed temporaries and changed identities require
manual review. A partially failed quarantine retains its plan and remaining lock; inspect
again before retrying. This is cooperative protection tested on local Windows storage.

In Librarian, **Recover interrupted export…** opens a folder chooser even when that
folder is not indexed. Its nonmodal window inspects in a worker and displays the full
resource list, export token and fingerprint. Choose **Quarantine listed resources** only
after reviewing that list; a changed state rejects the action and requires another
inspection. Errors preserve resources for review, including any partial recovery plan.
Closing the window cancels work that has not started and drops late results. A quarantine
already started continues in its worker; closing does not undo it. Application shutdown
does not yet guarantee draining every module worker.

Cherry catalogs retain download history even when a physical copy has been moved or
removed after deduplication. Alternate URLs confirmed as the same cataloged content are
saved in `catalog.db`, including URLs without a logical post identity. Profile merging
preserves these receipts and logical aliases before retiring the source profile. Keep
the catalog with its folder; deleting catalog history also deletes its download safeguard.
Preview records do not block an original download. Conflicting URL/content histories
stop the merge for review instead of replacing the earlier identity.

Profile merging requires the Native service and cannot start during an active download.
Already indexed copies move through the same verified Windows transfer used by Pickler:
their ID, curation and history remain, with a durable recovery journal. Current bytes must
match Cherry's stored SHA before moving. A previously missing Native hash is filled from
that verification. Unindexed files keep the engine's registration policy.
Merging preserves repeated copies in their original folder; use Duplicate Finder to
verify current bytes and curation before retiring any copy. Folder rename and permanent
orphan deletion are disabled here. Source catalogs and download receipts are retained.
Native and Cherry commits are separate. A failed acknowledgement stops profile merging,
reports destination paths and notifies both folders, including partial effects. Review
the journal before retrying; a failed Native transfer can restore its original bytes
without replacing current curation. There is no automatic cross-database rollback.

Download and merge names skip occupied paths if a counter is stale. This protects existing copies
under normal cooperative use; it does not reserve a destination against external programs
creating a file after the check.

## Offline copies and independent versions

Librarian's **Copy versions and offline catalog…** lists stored identities in pages of
100. Offline copies retain their tags, rating, provenance and generation metadata, but
are excluded from normal counts, searches, selections, previews and hash backfill.
Confirmed missing files and removed watched folders are archived rather than deleted.
An incomplete or unavailable inventory leaves unverified records unchanged.
Missing-file cleanup also requires an accessible, listable parent with stable identity;
a healthy collection root does not prove absence under a disconnected or replaced
subfolder. Linked/reparse parents require separate review. A file that reappears during
verification is skipped. Only a complete observed inventory admits archival by captured
copy ID and full state fingerprint, in batches of up to 256; changed identities or curation
reject the entire affected batch. No tags, hashes, generation, FTS or Cherry receipts are
deleted. Scan results show confirmed offline identities. Earlier confirmed batches remain
if a later batch fails or cancellation occurs; admitted errors remain visible. Filesystem
and SQLite observations do not form an atomic transaction.

In Librarian, select a watched folder and choose **Archive folder**. A worker
previews its indexed scope before a manual confirmation, with Cancel selected by default.
It shows active, already offline and total identities, including subfolders and nested
watched roots. The commit removes only the selected watched root and marks its active
copies offline; nested watched roots remain registered. No file is deleted or moved.
IDs, curation, generation, hashes, FTS and Cherry download receipts are preserved.
Prepared libraries inspect directory names in a worker, without reading image bytes.
Directory aliases share the reviewed scope; distinct case-sensitive names stay separate.
The folder may be disconnected: the confirmation then shows a literal catalogue scope,
using only its exact stored prefix. Unavailable potentially equivalent spellings require
review. Offline history remains in the preview. No filesystem snapshot spans SQL work;
observations are rechecked before admission and Native rechecks catalogue membership.
Pending physical transfer sources cannot be archived mid-publication. Unprepared libraries
retain legacy SQL matching until explicit identity preparation.

The confirmed scope is checked again inside the native owner transaction. Changes to
members, paths, availability or watched roots require a new preview; newer curation is
preserved. Checks are limited to one million catalogue rows, 256 directory prefixes, 256 KiB of
review evidence, 10 seconds per SQL read and a
30-second owner transaction. Exceeding a limit rejects the action, without accepting a
partial scope. Only a confirmed commit reports success. Indexing and hashing in Librarian
wait while it runs. Closing cancels before admission; an admitted command finishes in its
retained worker without blocking Qt. Reactivation requires explicit copy-ID review.
Archiving a folder does not pause Cherry downloads; application exit coordinates
module workers and accepted database work separately.

Select **All copy versions** to review active copies too. Select an ID and read its
complete stored state. **Keep offline** archives that identity without touching file
bytes. **Verify and make available** computes the current SHA-256 in a worker. If it
matches the stored current hash, the same ID and curation become available. Different
or unknown content creates a new ID with empty curation, provenance and generation
metadata while preserving the earlier version offline. An occupied active path or
changed reviewed state stops the action. Scanning alone never reactivates history.
The viewer binds edits to its displayed copy ID and rejects a replaced identity.

Gallery's external **Open folder** enumerates images in an owned worker, with
cooperative cancellation and latest-request delivery. Errors, inaccessible
subfolders, replaced roots or exceeded budgets preserve the previous view and
report failure; no partial folder is presented as complete. An empty successful
folder clears the previous set. Discovery uses the external request budget of
10,000 images / 4 MiB of path objects and a 30-second cooperative deadline;
use a smaller folder or Native library views for larger collections. It skips
symbolic subdirectories and rejects unsupported reparse points/deep trees.
No image decoding, indexing or Cherry writes are performed by discovery.

Gallery's Send menu opens Image Optimizer or Pickler with the selected paths,
reusing that tool's independent session. A tool that failed to load is disabled.
The obsolete Workshop action has been removed because it had no module receiver.
Application shutdown rejects late attempts to open a tool.

Gallery also applies tags, rating and search terms to imported external sets before
pagination. Registered paths use Native fields; absent paths can match their filename
and have no Native tags/rating. Filtering preserves input order and repeated paths.
It reads bounded SQL blocks in one read-only snapshot outside the GUI, without
registering files or editing originals. Filtered sets use the existing request limit
(10,000 paths and the Native payload budget); oversized requests fail explicitly
without displaying a prefix. Unfiltered sets retain page-only snapshot delivery.

For an unregistered external image, use **Register image for curation** in the
viewer. Its worker verifies the file and imports embedded generation metadata,
tags and rating into a new Native identity. Existing or offline histories require
review; this action never replaces their curation or changes the original file.
Once registered, tags and rating can be edited independently in Native.
**Export this folder's curation** explicitly exports the current image's folder
and subfolders to `panopticon.curation.db`, replacing its previous export through
the sidecar recovery contract. It stores per-copy curation and relative paths,
without generation metadata, image changes or Cherry catalogue writes. Import
conflicts remain pending review. Both actions run outside Qt's GUI thread; closing
cancels pending work and waits for admitted Native writes during app shutdown.

Gallery's advanced viewer decodes a QImage, reads file statistics and extracts
embedded metadata in its own worker. Each viewer keeps one active request and
the latest pending image; stale navigation/closed owners discard results. Source
identity, size and modification time are checked around loading to reject mixed
versions. Only the current preview is retained, with a maximum edge of 2048;
small sources are not enlarged by the decoder. Files over 256 MiB and sources
over 100 million pixels require review. Decoder plugins may allocate the full
source before scaling; this is not a total process-memory guarantee.

QPixmap creation/display stays on Qt's GUI thread. Fullscreen and resize reuse
the loaded preview without rereading files. Native and embedded curation are
combined only once the matching preview/snapshot are ready; native empty tags
and zero rating remain authoritative. Preview failure clears earlier embedded
state and preserves native curation. Decoder devices close explicitly, and error
delivery does not retain decoder tracebacks. Module shutdown tracks actual worker
completion without GUI waits. Cancellation is checked between phases; it cannot
forcibly interrupt a codec or blocked filesystem call. The viewer uses the active
theme with bilingual controls/tooltips; source bytes and Cherry data are untouched.
Character Recognizer also captures the native copy ID before decoding each image.
Manual tag additions/removals and reference learning require the displayed registered
identity and a confirmed curation commit. A changed native ID disables tag editing until
the batch is reloaded. Optional curation revisions use the complete stored state;
legacy snapshot consumers retain their two-query interface. The revision read uses
three bounded queries, up to 256 paths and 1 MiB, with a 10-second SQL budget.

Automatic recognition captures the whole selected scope before inference, in read
blocks of up to 256, without registering images. The scope is limited to 100,000 paths,
8 MiB of serialized bindings and 30 seconds for capture. Oversized selections fail
before approving a prefix or allocating a serialization of the entire large selection.
Bulk tagging submits one identity/revision at a time. A changed identity or stored
state stops the remaining batch and requires a fresh scan; confirmed tags remain.
A transient write failure can retry the unchanged tail. Missing native identities
never inherit tags through the path. This does not pin image bytes against external
replacement or make inference and SQLite an atomic transaction.

Recognizer workers remain retained through native thread completion. Closing cancels
pending reads and inference loops without blocking Qt; an admitted native write still
finishes. Application shutdown checks recognition and profile workers before
closing their services, within the shared active-module shutdown contract.

The initial native schema migration creates a SQLite backup beside the database before
rebuilding path uniqueness for active copies. Unsupported custom schemas are preserved
and rejected for review. Command-line curation application requires the migrated schema
and never performs that migration itself. Review supports at most 256 tags, 65,536
characters per stored field and 1 MiB serialized state; larger records remain stored
and require separate review. Closing the catalog cancels pre-admission verification;
an accepted database action continues, and the catalog can be reopened to see its result.
File verification and the SQLite commit are separate operations, without an atomic
snapshot spanning external file changes. These actions preserve Cherry catalogs and
their download receipts. Duplicate Finder applies curation priority to exact folder
scans and complete native groups across folders.

### Duplicate review and recovery

Select a folder in **Duplicate Finder**, choose **Exact content (SHA-256)** and scan.
Current file bytes and complete native copy states determine the recommendation. A
documented copy takes priority over a raw Cherry download even when all weights are
zero. Configurable weights compare tags, rating, generation data and provenance.
Conflicting or complementary information retains every copy for review. Unknown or
offline identities, links, physical aliases, captions and curation sidecars also block
retirement. The tree displays 100 copies per page; **View group in Gallery** sends the
complete image group, up to 1,000 images, for inspection.

For cross-folder discovery, select **Native library (exact groups)**, then **Find
native candidates**. Pages contain up to 25 active stored-hash groups. They read no
images and never authorize retirement. Select a group and **Verify selected group**
to read its current bytes and complete curation, up to 256 members. Changed, missing
or unreviewed copies block retirement; larger groups remain visible for separate
review without approving a subset. Pages reflect current catalog state.

**Prepare search index** explicitly builds or reuses the compatible partial index
through the central database owner. Reads and startup create no index. Construction
may hold other writes for up to 30 seconds, then rolls back if it exceeds its budget;
candidate reads have a 10-second budget. The index tracks hash and offline changes.
Global retirement requires the prepared index and rechecks every current member,
including additions or identity replacements since verification. Preparing the
index, changing options or selecting another group consumes the previous review.

**Select recommended copies** only marks safe exact candidates. **Retire selected
copies** shows the count, destination and full reviewed states for confirmation,
then rechecks every member, including the retained copy, before archiving the chosen
IDs. Their curation and history remain offline in the native database. Physical files
move to a persistent recovery folder on their volume, outside every source folder,
watched root and Cherry catalog ancestor. A retained copy may be on another volume. This action supports native Windows and never changes
Cherry catalog tables or download receipts. Known source URLs remain downloaded even
without their physical copy; previously unknown URLs may need one transfer to prove
that their content matches an existing hash.

Each retirement group has a durable recovery journal. A partial failure is shown with
its journal and moved paths; it requires review before retrying. SQLite and file moves
do not share an atomic transaction. Recovery moves do not free disk space. Explicit
restoration and manual permanent deletion by reviewed native ID are available below.
Neither action runs automatically. Dashboard closure keeps the event loop and catalog alive until Duplicate
Finder's accepted work finishes.

Folder scans admit at most 100,000 files, 1,000 groups, 2,000 candidate copies and a
4 MiB review. Exact hashing admits batches of 256 jobs; native snapshots and retirement
groups contain at most 256 copies. Watched-folder validation admits at most 256 roots.
Limits or inventory errors disable retirement instead of publishing a discardable
partial result. **Visual similarity** admits at most 2,000 images and 10 million pixels
per image, with four workers and bounded pair comparison. It never authorizes retirement
and performs no implicit cache writes. It can reuse previously saved pHash only after
checking current SHA-256; absent or unproven cache uses fresh decoding for review.
Visual groups compare remaining images against each group's first image. Similarity
does not imply that every pair in a group matches, and groups are not transitively
merged. The 2,000-image limit bounds this comparison; increasing it requires a
separate capacity review.

### Review recovery journals

Select **Recovery journal (review)** and paste or choose the `journal.json` shown
after a retirement. Press **Review recovery journal** to inspect one complete group.
Choosing a path does not start work. The worker validates journal structure and
contained destinations, reads native IDs and active occupants in one bounded
snapshot, then checks current SHA and file identity at original and recovery paths.
It also checks retained copies and external documentation. Neither the native DB,
the journal, image files nor Cherry catalogs are modified.

Recorded phases and move statuses are shown separately from observed evidence:
an interrupted process can leave them behind the actual commit or rename. The table
distinguishes verified retirements, offline IDs whose source is still present,
copies active at their original path, and cases requiring review. Replaced files with identical
SHA, changed native states, new occupants or unavailable paths remain pending.
A missing path counts as absent only when its parent is accessible; a disconnected
disk is not treated as proven loss. Select a copy to inspect IDs, both paths and
the retained copies. These observations do not authorize a restore or purge.

The review admits a journal up to 5 MiB, up to 256 native IDs, four file workers
with batches of at most 64 jobs, a 2 MiB report and a 10-second native read budget.
It rereads the journal before publishing evidence. Changes, limits, errors or
cancellation discard the entire result. The interface remains responsive and
dashboard closure waits for workers before closing the catalog. This is an
inspection at a point in time, without a global filesystem/SQLite transaction.

### Restore a reviewed copy by ID

After reviewing a recovery journal, select a verified offline copy and press
**Restore selected copy**. The confirmation shows its ID and captured paths;
**Cancel** is the default. A fresh worker check must still confirm the same native
state, journal, SHA, file identity and documentation before admitting effects.
Ambiguous copies, occupied paths, unavailable original folders or changed curation
require review. Folders are not recreated automatically.

For a verified retirement, Windows renames the recovered file to its empty original
path on the same volume, without overwriting. If retirement committed but the source
never moved, it reactivates that intact source without a file move. The owner rechecks
the complete native fingerprint, effective SHA and all active path occupants, including
case/Unicode aliases, within a 10-second check budget. It changes only the offline
flag of the same ID: tags, rating, generation, original/modified hashes, FTS and all
Cherry hash/URL/alias receipts are preserved. No new version inherits curation.

Each attempt has its own durable `restore-UUID.json`, preserving the original retirement
journal. A failed commit after a move leaves bytes at the original path with the ID
still offline; request a fresh review before retrying. No automatic file compensation
occurs. Once a move or owner command is admitted, cancellation or dashboard closure
waits for its verification, commit and journal without blocking the interface. Results
distinguish returned bytes from confirmed native restoration. A final journal failure
still reports a confirmed commit accurately. Subsequent actions require new evidence.
No global filesystem/SQLite transaction protects against later external changes.

### Manually delete a verified recovery copy

Review its retirement journal, select a **verified retired copy**, and press
**Prepare deletion preview**. This rechecks the current native state and information,
SHA-256, file identities and library scope. Inspect the displayed ID, recovery file,
size and verified retained copy. Then press **Permanently delete verified copy** and
confirm those captured values; **Cancel** is the default. A new selection or changed
evidence requires a new preview. Similarity or a recorded journal phase never approves
deletion. Only one copy is admitted per manual confirmation.

This permanently removes the recovery file, bypassing the Recycle Bin. It preserves
every native row, offline ID, tag, rating, generation record, hash, FTS entry, original
retirement journal and Cherry hash/URL/alias receipt. The curated copy takes priority
even with zero weights; complementary or conflicting information retains both copies.
External captions/sidecars, changed curation, replaced files, occupied original paths,
unavailable folders or ambiguous links require review. Recovery must remain outside
watched folders and portable projects. Deletion supports regular local Windows files;
network paths, alternate streams and hardlinked victims require manual review.

The worker repeats the preview and keeps the retained file protected against writes,
rename and deletion, while opening the victim exclusively. Those handles remain open
through the owner's serialized ID/state/scope approval and deletion of the exact opened
file. Native approval performs no database DML or schema changes. A separate durable
`purge-UUID.json` records each admitted attempt. Cancellation before marking deletion
preserves the victim, including while awaiting native approval; once marked, the
operation finishes and reports confirmed effects without blocking the interface.
Results distinguish approval, marking and confirmed physical deletion. A final journal
failure still reports a confirmed deletion; keep all journals for review. There is no
common filesystem/SQLite transaction or guarantee against later external changes.
Neither recovery folders nor Cherry receipts are automatically pruned.

In a prepared library, explicit online restoration verifies the current bytes
through a Windows read handle held until the Native commit finishes. Availability
and fresh canonical/physical evidence change in that same transaction. Identical
bytes retain the reviewed ID and curation; changed or unknown bytes create a new
clean ID and preserve the previous one offline. Occupied/ambiguous identities or
missing proof require review. Duplicate recovery keeps moved bytes and its partial
journal if the Native commit fails; it never overwrites a new occupant.

### Explicit perceptual hash phase

Select **pHash by folders (save)**, enter 1–32 separate absolute indexed folders,
and press **Calculate and save pHash**. This phase is independent of SHA-256 backfill.
Images without a known native SHA are reported and require that separate phase first.
Choosing folders or changing budgets never starts calculation automatically.

The worker checks current bytes against the effective native SHA, with file identity
checks before and after processing. Decoding is surrounded by two SHA reads from the
same unbuffered handle. It saves derived hashes in native batches of at most 64,
preserving curation, generation metadata and all portable Cherry databases/receipts.
The evidence registry is prepared only by this explicit phase; ordinary reads and
startup do not create it. Cache evidence includes native copy ID, SHA and algorithm
library versions. Legacy values, changed content, offline copies or changed algorithm
versions cannot be reused. Even valid cache reuse reads current SHA before skipping
decoding. External changes after verification still require a subsequent check.

Adjust limits up to 100,000 known images per run and 10 million decoded pixels per
image. An initial image limit rejects the whole scope before preparation. Unknown
hashes, unreadable files, mismatches and oversized images are reported; at most 20
issue samples are shown. Confirmed batches survive later errors or cancellation.
The stored count includes only acknowledged commits. Dashboard closure waits without
blocking the event loop for accepted writes before closing the catalog. This phase
uses CPU workers and never authorizes retirement based on similarity.

Prepared path-identity libraries resolve both folder-overlap and pHash scopes
in the worker using Windows directory identities and literal canonical ranges.
Unicode aliases resolve to the existing directory; case-distinct directories stay
separate where Windows distinguishes them. Actual repeated/nested scopes are
rejected. Missing/ambiguous directories or incomplete identity coverage require
review, with no partial report. SQL snapshots end before filesystem observations.
Legacy libraries keep their SQL behavior without implicit migration.

### Folder overlap and pair classification

Select **Folder overlap (review only)** in Duplicate Finder, then paste absolute
indexed folder paths, one per line, or use **Add folder**. Compare 2–32 separate
scopes: repeated or nested folders are rejected. **Compare folder pairs** returns
every pair in the chosen batch, up to 496 pairs, from one native read snapshot.
No image decoding, indexing, Cherry catalog access or file changes occur.

The report counts active copies, known and unknown hashes, and unique effective
SHA-256 values per folder. Duplicate copies within a folder count once in its
hash set. Jaccard is shared unique hashes divided by their union. Select a pair
to inspect each folder's coverage and directional containment, which can differ
from Jaccard. Empty or unknown sets show insufficient evidence. The adjustable
percentage threshold, initially 51%, classifies high or partial overlap for review.
It never authorizes automatic merges or retirement; use exact group verification
for that decision, preserving curated copies and all Cherry download receipts.

Comparison admits at most 250,000 active copies across the selected scopes,
256 KiB of report data and a 10-second native read budget. A limit, cancellation
or error invalidates the entire report; no partial prefix is published. Choose
a smaller complete batch when needed. Changing folders or threshold consumes
the captured report. Scopes follow stored native paths; this classification does
not prove current physical bytes, aliases or complete curation.

### Metadata Hub: editing and generation history

Load an image and switch to **Editor mode** to replace its prompts. Clearing both
fields removes embedded generation metadata. **Save changes** requires a currently
indexed, writable original outside Cherry folders. Review the file and copy ID in
the confirmation before updating it. Reading metadata and decoding previews run in
a worker; the interface remains available for cancellation and coordinated closure.

Before publishing an edit, Panopticon saves the complete original and a recovery
journal under its `metadata_recovery` tool cache, outside watched collection roots.
The same native copy keeps its tags, rating, sources and immutable original hash.
Its current generation fields, current hash and search index update together with
a history record containing the previous native and embedded generation data.
**Generation history** shows earlier values in pages; the current curation remains
separate. A perceptual hash from different bytes requires explicit recalculation.

**Export copy** requires a fresh filename with the same extension, outside Cherry
folders and without existing native path history. It does not update the source's
native identity. JPEG edits preserve the compressed image stream; WebP output is
lossless. AVIF output is re-encoded and can change pixels. Supported files are
single-frame PNG, JPEG, WebP and AVIF, up to 256 MiB and 20 million pixels.

Results distinguish file publication from a confirmed native update. A partial
result requires review using its recovery journal and backup; there is no automatic
disk rollback or atomic transaction spanning the file and SQLite. External editors
can still race with revalidation. Reload the image before another operation.
Backups remain available after success and are not automatically deleted.
A native update is confirmed by a bounded historical receipt for its operation ID.
If the commit response is lost, Metadata Hub checks that receipt once without
resubmitting the edit. A missing or conflicting receipt leaves the published
file and backup for review. Confirmation proves the historical commit; later
file, identity or curation changes require separate current-state review.

### Reviewing a producer recovery journal

Inspect one explicit Metadata Hub, Cropper or Image Optimizer journal:

```bat
venv\Scripts\python.exe scripts\producer_journal.py --db "panopticon.db" --journal "cache\derived_recovery\<operation-id>\journal.json"
```

Metadata Hub journals use the `metadata_recovery` tool cache. This command opens
Native read-only and never prepares schema, resubmits a write, restores bytes,
edits a journal or deletes backups. Its JSON separates the historical receipt
from current file SHA, copy ID, curation fingerprint, generation and offline state.
`confirmed_current` describes the result copy; the parent may since have changed.
After an original metadata edit, the source's current bytes naturally differ from
its pre-edit SHA. Review `backup_matches_source` separately.

`published_bytes_without_receipt` needs explicit reconciliation; a confirmed
historical receipt with changed or missing current output never authorizes replay
or deletion. Native snapshots close before hashing and are checked again afterward.
Observed concurrent changes yield `changed_during_review`. Unknown/malformed
journals, unsafe paths and limits remain unresolved. Reviews are bounded to one
journal (2 MiB), files of 256 MiB and a report of 32 KiB. Current curation above
the existing copy-state limits fails explicitly. The review fingerprint identifies
this observation; it is not a reservation against external editors.

Exit 0 means a stable report was produced, including cases still requiring manual
review. Exit 1 means concurrent changes; exit 2 means inspection failed.
After inspecting the report, explicit reconciliation requires its exact fingerprint.
Close the application's Native writer before using the CLI:

```bat
venv\Scripts\python.exe scripts\producer_journal.py --db "panopticon.db" --journal "cache\derived_recovery\<operation-id>\journal.json" --reconcile --expected-review-fingerprint "<review_fingerprint>"
```

This opens an existing ready Native database without migration or schema repair.
A matching receipt is acknowledged without replay, including when the current
file has changed or disappeared. An export review creates only an evidence record.
With no receipt, one derived registration or original metadata commit requires
unchanged source identity/curation, current result bytes and verified generation;
original edits also require the unchanged backup and previous generation. Known
Native destination identities, changed observations/aliases, unsupported metadata
or a stale review remain pending. It does not reinterpret conflicting real values.

The action writes a separate `reconciliation-<UUID>.json` intent before admission,
outside watched/Cherry folders. It retains the original producer journal, image
and backup. Admitted Native work drains through cancellation; a lost reply is
checked against its receipt once without resubmission. Database/evidence failures
remain reviewable, and a historical acknowledgement never restores missing bytes.
Existing guards require manual review and are not automatically cleared. External
file edits can still race with checks; post-commit review reports current state.
For reconciliation, exit 0 means the action was recorded; inspect `current_status`
separately.

In the desktop dashboard, open **Recovery journals**, select one `journal.json`,
then **Review current evidence**. The window shows current source/output/backup
hashes, Native IDs, curation summary, revision checks and the historical receipt.
Its explicit action distinguishes historical acknowledgement, export review,
pending derived-copy registration and pending original metadata registration.
It reuses the application's open Native writer; do not close the app for this GUI.
Changed or conflicting evidence requires a fresh review. A successful action
consumes that review and records current state separately from historical confirmation.

Hashing, image verification and Native admission run in one retained worker.
Closing cancels before admission and waits without blocking the GUI for accepted
work and final native thread cleanup. The dashboard closes its Native owner only
after this worker exits. Producer images, backups and journals remain untouched.
Original Metadata Hub backups are retained until an explicit, per-operation
purge is reviewed and confirmed. The backend verifies the current online copy's
bytes and generation, its unchanged identity/curation revision, the selected
backup's bytes, and its complete historical generation record and matching
receipt. Earlier-operation backups can be reviewed after a later verified edit;
this preserves all intervening history and the current file. Unknown or pending
history, changed evidence, indexed/documented backups, hard links and portable or
watched recovery folders require review and cannot be purged.

On Windows, open handles pin the current file and exclusively pin the selected
backup through approval and deletion by handle. The Native owner approves current
revision/history/scope without deleting or updating any Native rows. Separate,
immutable prepared/approved/complete evidence records never overwrite earlier
records or the producer journal. A lost approval reply prevents deletion; queued
approval can be cancelled and admitted approval drains. Cancellation before the
delete mark preserves the backup; once marked, completion records the actual
deletion even if the final evidence write fails. No cleanup is automatic and
there is no joint filesystem/SQLite transaction.

In **Recovery journals**, review one original Metadata Hub journal, then choose
**Review original backup purge**. This worker preview verifies the backup and
current copy without deleting anything. **Permanently delete reviewed backup**
opens a per-operation confirmation showing the backup path, size and SHA-256,
operation ID and current copy kept. The default is No. Confirmation consumes the
preview and the worker rechecks it before effects; selection changes, new reviews,
changed evidence and failed previews invalidate eligibility. Exports, derived
outputs, pending metadata commits and absent backups cannot offer this purge.

One worker handles review, reconciliation, purge preview or confirmed purge.
Nested confirmation cannot admit another action or a late action after closing.
Closing before the delete mark preserves the backup; after deletion, accepted
evidence work finishes before native thread cleanup. The GUI reports confirmed
deletion separately from a failed final evidence write. History, curation,
receipts, current images and producer journals remain preserved. Live concurrent
Windows validation and manual review of old guards/partial evidence remain open.

### Metadata in transformed outputs

Cropper and Image Optimizer stamp and verify a temporary output
before publication. PNG, JPEG and WebP metadata updates preserve the encoded image
data; AVIF receives its metadata in the initial encoding, avoiding a second pass.
Unicode prompts, generation settings, raw workflows, tags and ratings round-trip
through the shared payload. Ambiguous or oversized metadata requires review and
does not count as a successful preserved output.

Image Optimizer and Cropper use stable cache names derived from each source path to distinguish
equal basenames. It requires a fresh destination outside Cherry folders and rejects
active or offline native path history when using the application's data service.
For indexed sources, their application workers capture the source ID and full revision,
prepares the additive receipt schema once, and verifies its own output bytes and
generation data. A recovery journal is flushed before non-overwriting publication;
approval and final registration recheck the source revision and native destination.
The new copy has its own ID and SHA-256, generation data, FTS entry and historical
receipt. It starts without central tags/rating, pHash or Cherry origin/receipts;
preserved embedded metadata remains separate from central curation.

If publication succeeds but registration, receipt confirmation or journal completion
fails, the result reports an output needing review and its journal path. It keeps
the file and does not automatically retry or delete it. After publication, cancellation
waits for native confirmation in the worker. The journal lives in `derived_recovery`
under the configured cache, outside watched/Cherry folders. Keep it for manual review;
a ready-to-publish journal after interruption does not establish whether a file was
published. Receipt acknowledgement establishes a historical commit, not current
availability. Disk publication and SQLite registration are separate operations.

External sources without a native ID retain export without automatic registration
and the bounded read-only destination check. The indexed flow uses owner approvals
without a redundant per-image RO scan. The owner reuses bounded destination keys
between registrations and refreshes after external commits or other writes, with
complete fallback above cache limits. No read transaction remains open between images.
The Tagger BBox editor reads its source and work draft in an owned QThread.
Scene and box coordinates remain original pixels, without downscaling. Inputs
are limited to one frame, 256 MiB and 20 million pixels; work drafts to 8 MiB.
Editing, saving and navigation are blocked until loading and native cleanup finish.
A failed navigation retains the previous image/document. Unreadable or mismatched
drafts are rejected without creating an empty replacement. Close/Escape retains
the decoder and discards late results; no original is modified by loading.
Saving runs in an owned worker and keeps the captured fields/image immutable until
native completion. It pins the source on Windows and verifies its freshly captured
SHA-256; draft identity/hash are checked before publication. One exclusive guard
per draft prevents competing editor saves; stale guards remain for manual review.
The work JSON is staged, decoded and flushed before an atomic file rename/replace.
Compositions stage a new image, transfer and verify the source generation metadata
while the source remains pinned, and hash the final stamped bytes. PNG/JPEG/WebP
stamping preserves the encoded image pixels. Invalid metadata or a failed stamp
stops publication; draft-only edits preserve existing compositions. New images
never replace occupied paths, including original aliases/hardlinks. An existing composition blocks a new
composition at that name; it is preserved for review. Navigation/close after Save
waits for successful publication and actual native completion. Closing cancels
before publication; an image already published finishes its draft commit.
Image and draft commits are separate: a failed draft commit keeps the published
image and a recovery draft, reporting both paths without automatic deletion/retry.
A failure after the draft commit is reported as committed, even during cancellation.
Legacy composed output images without source/output proof remain preserved for review.

Regular Tagger captions validate the source/output image pair before calling a
provider. Different images sharing a caption stem and orphan captions require
review; skip, overwrite and append never silently attach a caption to another
image. Image copies preserve their exact bytes; captions publish from flushed
temporary files. Cancellation before publication discards the result. If a new
image publishes but its caption cannot finish, the image and a `.caption.guard`
receipt remain for manual review; the item is reported as failed. Nested outputs
inside Cherry catalogs/curation sidecars are rejected before creating folders.
Ideogram drafts record the source SHA-256 and the output SHA-256 when a
composition is saved or a pair is exported. AutoBox and capture verify those
bytes before using an existing output, including the shared style inference.
Legacy drafts without source proof require inspection and an explicit Save or
rebuilding; an unowned composition remains preserved for review. Capture and
AutoBox cooperate with the editor guard and reject concurrent draft/JSON edits.
JSON and work drafts publish through flushed temporary files. A failed work
draft commit retains the exported pair and its review guard without reporting
success. Indexed Ideogram sources capture their Native revision before provider
work, including shared style inference. Approval and a durable journal precede
publication; draft and Native receipt confirmation precede success. Modified
compositions receive a new Native ID with empty curation; byte-identical exports
retain initial curation independently. Existing verified outputs retain their
current ID/curation. External sources export without automatic registration.
Late cancellation finishes admitted publication; failed draft/Native commits
retain the pair, guard and journal for review. The final summary retains errors.

Regular Tagger uses the shared Native service from the app context. It captures
the source revision before provider work, prepares the derivative schema once per
batch, and approves/journals before publishing. New byte-identical copies retain
initial curation and download identity independently; a source without a known
hash requires SHA backfill first. Existing verified Native outputs retain their
current ID and curation when only the caption changes. External sources export
without automatic registration and retain the bounded destination-history check.
Success follows Native registration and receipt confirmation. Registration failures
keep the pair, guard and journal for review; late cancellation cannot hide them or
undo an admitted commit. Lost acknowledgements query receipts without resending.
The final UI summary retains per-image errors instead of erasing partial effects.

Caption Review requires exactly one same-stem image and bounded, readable UTF-8
text. Saves and bulk edits use the text snapshot actually reviewed, verify the
image identity under a Windows handle, share the producer caption guard and
replace from flushed temporary files. Changed captions/images, orphan captions,
ambiguous stems and protected Cherry paths require review. Writes and bulk edits
run in owned workers; navigation waits for the previous Save and native completion.
Close finishes an admitted Save. Failed saves retain the buffer and keep Reload
available even while the parent module shuts down. Reload explicitly discards
unsaved local text. Bulk edits are per-file commits; a later failure reports that
earlier changes may already have been saved, without pretending to roll them back.

Cropper retains the complete received image set, including repeated paths, and
shows the current position with Previous/Next controls. Navigation keeps the
current normalized crop settings; **Save Crop** exports only the displayed image.
It never saves other images automatically. Navigation is disabled during a save
dialog or worker. A new explicitly received set replaces the queue; an already
running save still uses its captured source and rectangle. Drops retain every
accepted image, and opening a single image starts a new one-image set.

Cropper decodes its bounded preview in a worker, with one active and the latest
pending image. Saving is disabled until the current image is ready; failed loads
cannot reuse a previous source. Normalized selections still crop original pixels.
The save dialog keeps its captured source/selection even if another preview is
requested inside the dialog. Closing retains decoding until the actual thread exits.
Cropper protects existing destinations even for explicitly chosen save paths. Its
worker registers indexed recrops through this contract; external sources remain
unregistered.

Watermarker publishes a new public copy through a private temporary file,
one encoding pass, full decode/privacy verification and a no-replace rename
on Windows. Existing outputs, Native destination history and Cherry folders
are protected. Missing/changed assets abort publication; source and assets
stay untouched. Embedded metadata is deliberately removed; these copies
do not inherit Native curation or register automatically as dataset derivatives.
Inputs are limited to 256 MiB, one frame and 20 million pixels; pattern work
is bounded. Preview decoding/rendering and saving share one worker, with one
latest pending preview and one explicit save. GUI updates use detached QImage
results; save takes priority after cancelling the active preview. The save
dialog revalidates its image/settings, existing destinations are rejected,
and a successful save opens its output folder. Closing cancels before
publication and retains the worker through final native cleanup. A copy
already published stays on disk.

Format Converter is retired from module discovery and cannot be opened through
the application loader. Existing converted files remain untouched. Its legacy
implementation stays in Git for compatibility and historical tests; shared
metadata and image codecs used by active tools remain available. This retirement
does not imply that every training pipeline supports every image format.

The shared stamping API requires `prepared=True`, meaning a private temporary
output owned by its producer. It does not authorize editing an indexed original.
Use Metadata Hub's reviewed operation for such edits. Batch conversion verification
is read-only and no longer repairs published files automatically. AVIF producers
use `encoder_options` before saving and `verify_prepared` afterward.
Prepared stamping accepts single-frame images up to 256 MiB and 20 million pixels,
with at most 256 KiB of shared metadata; JPEG EXIF also has its segment size limit.

Cherry advances a source's incremental discovery frontier only after a complete
remote scan and durable catalog flush, using the scan's UTC start time. Artist
registration and transfer counters cannot advance it. Interrupted scans keep
the previous frontier; downloads interrupted after completed discovery keep
their durable pending queue. Catalog and index remain separate portable DBs.
A legacy timestamp without full-history coverage triggers a complete scan.
Previously incorrect frontiers with coverage already marked require review
and an explicit Rescan; this update does not inspect or reset real profiles.

Native write admission copies only bounded plain data: an estimated 4 MiB per
request, 1 MiB per string/bytes/path field, 65,536 visited values, 10,000 items
per container and nesting depth 16. Requests exceeding these bounds fail as
whole requests; no prefix is written. Producers must submit deliberate batches.
Closed/full services reject before copying. Custom object hooks and cyclic
payloads are rejected. Metrics count rejected payloads without storing content.

New curation stays within 256 tags per copy and 256 characters per normalized
tag, matching portable restoration. The writer checks the resulting total
inside the same transaction, including replacement deltas and queued writers.
Old oversized curation remains stored and can be reduced or rated; no tags are
automatically removed. Unicode lowercase expansion is checked before storage.
Native reads also snapshot bounded plain input before opening SQL. All reads
have a 10-second default budget; existing discovery APIs retain their timeout
reason. SQLite progress checks interrupt long queries and release their reader.
Cancellation is checked before admission and after result work, so cancelled
or late results are not delivered. This is cooperative SQL cancellation: it
does not forcibly terminate arbitrary Python work. Count and page still share
one read-only snapshot. Metrics separately count rejected read payloads.

The Qt reader validates input without arbitrary deepcopy hooks. Invalid requests
use queued error delivery without opening SQL or starting another thread, while
the existing one-active/latest-pending behavior remains. Old tickets and closed
owners discard late results.

Legacy path pages, previews and hash-backfill batches require exact integer limits from
1 to 10,000 and nonnegative SQLite integer offsets/cursors. Negative LIMIT can no
longer turn a paginated request into an unrestricted query. These responses and
Librarian selections accumulate rows incrementally within an 8 MiB estimated
Python-object budget, with a 1 MiB field cap; oversized results fail explicitly
instead of returning a partial list. Count and page share the same read snapshot,
and complete selections still reject transfers that require streaming. Metrics
count oversized responses without retaining their content. Cancellation and
deadlines retain priority over a response-size error.

This bounds the accumulated response, not total process RAM or a temporary cell
already decoded by SQLite. Other full legacy APIs still need consumer migration
and bounded responses.

Gallery sidebar/viewer and Librarian now read tag suggestions in pages of at most
200. Matching uses Unicode casefold and literal containment, including `%` and
`_`. Librarian provides previous/next navigation through matching vocabulary;
statistics read counts/folders without materializing every tag. Suggestions are
optional hints: users can still type any tag manually. Typing invalidates previous
results immediately and debounces new requests by 150 ms. Readers keep one active
request and the latest pending request, discard stale results and close with their
owner. Pages use binary-name cursors and independent snapshots; they do not freeze
the vocabulary across edits. Legacy full-vocabulary APIs retain compatibility.

Librarian missing-file reconciliation reads native inventory by copy ID in pages
of at most 256. It captures an upper ID at the start, excluding later IDs created
by the central writer from that sweep. Each page has its own snapshot; this is
not a frozen snapshot across pages. A private reader stays in the worker's thread
and ends its transaction after every page, before filesystem work. The service
retains input/result limits, per-page deadlines, cancellation and read metrics.
Readers reject use from another thread or after their scope closes.

Missing candidates retain their initial copy ID and accessible parent identity in
an automatically closed temporary file, capped at 256 MiB. All pages, temporary
record counts/bytes/SHA and parent identities are checked before the first archive.
The parent cache and review blocks are limited to 256. A failed/cancelled read or
temporary-file limit cannot authorize a partial inventory. The current copy must
still have its initial ID; a replacement at the same path requires another scan.
Fresh state fingerprints, absence and directory identity are checked again before
each existing writer transaction. Confirmed earlier batches remain if a later
archive fails or is cancelled. This moves records offline without deleting files,
curation, history or Cherry receipts. The temporary is not a recovery journal.
Disk discovery now uses a private record stream and SQLite path index, each
capped at 128 MiB, with a 2 MiB SQLite page cache and <=64 KiB per record. Seal
checks the complete stream/index before registration; each <=100-row delivery
checks its bytes again, and another full check precedes absence reconciliation.
Presence is queried by native pages of <=256 paths instead of a full Python set.
Lazy scandir traversal avoids per-directory filename lists and caps open directory
handles at 64; an exceeded depth or inaccessible directory makes the pass
incomplete. Worker errors retain at most 32 messages of 4096 characters.
Storage failure, corruption, cancellation or limits cannot authorize archival
using a prefix. The private spool is closed/removed before worker completion and
is not a journal. It trades extra temporary disk work for lower Python memory.
Cherry catalogs reuse one RO connection with <=128 rows per short snapshot and
an initial rowid frontier; each snapshot ends before file checks or spool writes.
Oversized/invalid source fields are flagged for review, never delivered as
accepted truncated metadata. Existing Cherry catalogs, schema and receipts are
not modified by Panopticon SQL. The pass has no common snapshot across pages;
later records need a subsequent scan. Filesystem/SQLite checks are not atomic.
Legacy list-returning inventory APIs remain available for other consumers.

The native owner exposes an ephemeral revision token: service epoch, sequence
and monitor health. Confirmed commands that changed SQLite's total_changes advance
it after commit; rollback, cancellation and empty writes do not. This counts
committed SQLite changes, not necessarily semantic differences in matched UPDATEs.
The same persistent owner connection polls PRAGMA data_version while idle and
before commands to detect external commits. Multiple external commits can coalesce.
Monitor failure/recovery/closure changes its health token. Reading revision_snapshot
copies local primitives under a short lock without SQL/stat or writer waits;
logging happens outside that lock. Epochs change when a service is recreated.

Gallery's module/viewers and Librarian poll that local token every 250 ms and
coalesce refreshes until their existing readers are idle. Notifications preserve
typing, vocabulary cursors and current pages, and avoid cancelling a slow read on
every commit. Librarian retains externally supplied selections and protects an
active handoff/export; reduced native results clamp to the last available page.
The initial token is captured before first reads, so commits during view creation
are not missed. Owners stop their timers and discard pending notices on closure.
Viewer curation refreshes without rereading image files. Physical publication
refresh and Gallery thumbnail source validation are described below; other
consumers still need integration.

This is eventual invalidation, not a durable log, receipt, approval fingerprint or
frozen DB revision attached to a read result. A busy writer/read/export can delay
notification. External commits still require valid schema/FTS; monitoring does not
repair their integrity. FIFO scheduling remains unchanged. Other consumer caches,
physical cache invalidation and live WAL pressure remain open.

`scripts/library_scheduling_selftest.py` verifies ordering on temporary Native
databases. A reviewed restore followed by an interactive tag edit succeeds in
FIFO order; executing the edit first correctly rejects the restore because its
reviewed state changed. Two ratings on one copy also depend on order. Ratings on
distinct copies commute in that fixture; this does not establish independence
for global tags, registration, lifecycle or maintenance operations. These are
policy evidence tests, not a priority scheduler. The writer still uses FIFO.

Native keeps global FIFO for accepted writes. Librarian observation/hash producers
submit at most 100 records per write and wait for confirmation before submitting
the next. This is a conservative row bound, not a measured universal optimum or
a cap on SQL duration. Hash reads can still contain more than one write batch.
With `cancel_event`, the worker facade waits under queue pressure and retries only
`LibraryQueueFull`, which specifically means no command was admitted. Command,
payload and shutdown failures are not retried. Stop cancels queued work where
possible; already running writes settle and remain included in confirmed counts.
The legacy facade without that option remains atomic and does not silently split
requests. Whole discovery memory, active transactions and long maintenance remain
separate work; FIFO does not guarantee an immediate rating under sustained load.
`scripts/library_batch_selftest.py` exercises private admission and cancellation.

Native `metrics_snapshot()` now includes sampled physical `wal_bytes`,
`wal_status` (`unsampled`, `present`, `absent`, `error`), sample age, observer
state and stat duration/error counters. The existing owner samples outside SQL
transactions, at most once per second. Sampling failures are nonfatal and clear
the current size; snapshots do not perform SQL/stat or wait for the owner. A busy
owner delays samples, so check age and observer state before interpreting them.
An absent WAL is not proof that a disk/database is healthy. Physical size can
include reused space and does not measure pending frames or checkpoint progress;
the sampler never requests a checkpoint or changes durability/pragmas.
[SQLite explains WAL reuse and checkpointing](https://www.sqlite.org/wal.html).

`queue_busy_seconds` and `reads_busy_seconds` measure continuous nonempty queue
and read-call occupancy; overlapping work keeps that interval open. They are not
the age of the oldest current item/reader or measurements of SQLite locks.
`write_active_seconds` is elapsed time for the current owner command. Metrics
retain only fixed scalar state, with no paths, payloads or per-request history.
A slow filesystem stat can delay the owner while snapshots remain available;
these observations are diagnostics, not deadlines or automatic pressure control.
`scripts/library_wal_metrics_selftest.py` verifies private WAL/occupancy behavior.

Gallery, Librarian and Optimizer reuse the core thumbnail loader with independent
ownership; unloading one does not stop another. Librarian admits only its current
page; Optimizer previews the first 50 queued files while retaining the full processing
queue. Source stat, decode and cache validation run in workers; Qt only paints the
returned small image. Same-count input replacement refreshes the preview. Optimizer
invalidates its pixels on library notices delivered to Qt, including notices from
workers. Librarian's enlarged image dialog defers close/Escape until its actual
decoder exits. Optimizer's format analysis runs in a separate latest-request worker
and discards results from a replaced source. These previews never modify originals.

Gallery grids own independent thumbnail loaders and pools; unloading one
does not stop another. Up to four workers run per grid, with at most 256 pending
requests. Navigation drops pending old-page work, cancels active old requests and
discards their late results. Shutdown clears only its own pool and polls actual
thread completion without a GUI wait. The compatibility `get_loader()` factory
remains available, but active Gallery grids no longer share that singleton.

Each cache is an LRU bounded to 256 images and 16 MiB of retained decoded pixels.
Keys include path and requested dimensions (maximum 512 per edge). Even cache
hits asynchronously check file device/identity, size and nanosecond mtime in the
worker; decoding verifies that the source identity did not change. QImageReader
uses decoder scaling when supported and explicitly closes its device. Source
limits match preview (256 MiB/100M pixels); plugins may still allocate a full
source image, so cache/queue limits are not a total process-memory guarantee.
Cache values use QImage copy-on-write semantics; QPixmap construction stays in UI.
Failures show a localized unavailable label instead of an endless placeholder.

Native also exposes a coarse `preview_revision_snapshot()`: potential physical
publication commands (`commit_metadata_edit`, legacy `update_file_metadata`,
`register_derived_copy`, `restore_duplicate_copy`) advance it after a changed
commit; unknown external commits invalidate it conservatively. Ordinary local
curation, observations and hash backfill retain image caches. Gallery clears its
cache on that hint, while worker stat validation detects other changed sources.
Old cache epochs cannot repopulate cleared entries. This is not a content hash,
durable publication proof or defense against external edits preserving all stat
fields. An open viewer also follows this physical hint and asynchronously
reloads its current preview, file metadata and fullscreen after busy readers or
accepted curation edits settle. It retains Native curation, unfinished tag input
and navigation; multiple notices during a slow preview coalesce to the latest.
Local tags/ratings do not decode files again. Unknown external commits can reload
unaffected images conservatively; file edits without a Native notice are checked
on later navigation, not by a filesystem watcher. Other consumers remain open.
`scripts/thumbnail_version_selftest.py` verifies private image/cache/window cases.

`scripts/path_identity_policy_selftest.py` reproduces current path-policy gaps on
private Windows files: ASCII case variants can refer to one file but register
two Native IDs with independent curation; Unicode folder aliases can disagree
with legacy SQLite LIKE counts. Synthetic case-distinct paths also demonstrate
that ASCII LIKE combines scopes regardless of filesystem rules. Tests preserve
both histories when one spelling is archived. The filesystem-aware
policy preserves spelling and separate copy histories. Worker-only
`LibraryService.inspect_path_identity_page()` prepares at most100 observations
per page, with a fixed initial ID boundary. Its SQL snapshot closes before
Windows name probes. Offline/unavailable/reparse paths have no guessed key;
hard links retain distinct opened names. Revision changes mark the preview stale.
This is preparation, not authority to merge/delete. Explicit Native
`prepare_path_identity` takes a consistent SQLite backup before additive DDL;
`publish_path_identity_page()` rechecks disk evidence before ≤100-row FIFO SQL
CAS. Existing paths, IDs, curation, history and FTS are unchanged. The nonunique
canonical index keeps conflicting IDs for review; no record wins automatically.
Status/match APIs are bounded diagnostics.
Explicit worker `backfill_path_identity()` processes all rows within its fixed
initial ID boundary in ≤100-row batches, counts confirmed commits, and cancels
between probes/admissions. It preserves previous confirmed evidence on failure;
a new explicit pass safely rechecks it. `resolve_path_identity()` asks Windows
before its SQL snapshot. It selects a unique ID only when coverage is complete
and no online rows are unresolved; collisions/incomplete/offline remain review
results. A bounded one-entry coverage cache follows a transactional Native SQL
clock: file inserts/deletes, changed path/offline bindings and registry writes
advance it even through other SQLite clients; rollback does not. Reader
population requires coherent query-only snapshots without dirty reads, because
rolled-back epoch numbers can later be reused. Known ingestion transactions can
also carry exact coverage counts forward, published only after successful commit.
That optional hint uses the token captured inside the transaction: it never reads
SQL after commit to acknowledge a possible intervening foreign write. Exact
Native triggers, expected epoch increments and unchanged canonical memberships
are required; foreign/temporary triggers, unexpected bindings or a changed epoch
force an authoritative recount. A cache failure cannot report a committed batch
as failed. Ordinary
curation retains coverage while match rows read current ratings. Producer
destination guards recognize only the exact verified Native clock triggers,
retaining their warm path cache; foreign/altered/temporary triggers still force
a complete refresh before another approval. Offline and collision safeguards
remain unchanged. Readers validate
owned clock/table/index/trigger definitions before cache use; incomplete old
preparations work uncached until another explicit backed-up prepare. These APIs
route the indexer's bounded worker registration after explicit preparation:
resolved aliases reuse the existing ID and stored spelling; new files and their
identity evidence commit together with FTS. Case-only parent renames refresh stale
canonical evidence under the same curated ID, after reopening and rechecking the
saved name. Physical file IDs only locate candidates; distinct hard-link names
never inherit curation automatically. Ambiguous or unavailable saved names reject
the whole batch. Explicit preparation backs up prior owned registries before
adding the physical lookup index; ordinary ingestion creates no schema. Repairs
invalidate coverage hints so canonical conflict counts are read again.
Saved non-NULL provenance, immutable
original hashes, tags, ratings and generation remain preserved. Ambiguity,
incomplete coverage, unavailable online evidence or a changed SQL clock rejects
the whole batch; incomplete indexing cannot archive omissions. Offline exact
histories remain offline. Stop waits for running commits; admission retains FIFO.
Unprepared worker batches retain legacy behavior, with a writer-side guard
against preparation racing admission. Other legacy mutations and callers without
the worker cancellation contract remain open. No aggregate filesystem/SQLite
snapshot or hard I/O deadline is claimed; physical evidence expires before SQL.
Librarian exposes explicit path preparation and paginated review; it can check
one image spelling and open retained-copy histories without merging IDs. Stop
keeps confirmed evidence; closing waits for actual reader completion.
Existing lookups, other registrations and folder prefixes still require
migration. Prepared Gallery/Librarian folder readers now resolve Windows names
in their worker before SQL, then use literal binary ranges through the canonical
index for counts, previews, search and selection. A short current Native snapshot
provides coherent results; later complete ingestion can advance it without
invalidating the directory. Rechecking directory identity ignores changes in its
contents, but rejects replacement/rename/unavailability. Incomplete evidence is
reported for review. Album pages aggregate counts and first covers in one SQL
statement, preserving watched-folder order, recursive overlaps and empty albums.
Legacy unprepared libraries retain their prior scope rules without implicit DDL;
unbounded legacy inventories retain their complete contract pending materialized
delivery. `scripts/folder_scopes_selftest.py` verifies these private contracts;
`scripts/folder_scopes_benchmark.py <baseline-repository>` compares a private SQL
300k fixture. These measurements do not substitute real Windows/Cherry validation.
Prepared inventory pages use the same observed canonical scope while retaining
one private idle reader connection across pages; SQL snapshots close before folder
probes. The fixed initial ID frontier still excludes later additions.
When a completed identity backfill includes known missing bindings, **Sync folder**
can reconcile those records before ready-only ingestion. It requires a complete
discovery, the observed directory scope, accessible stable parents and repeated file
absence checks. Only file/path-not-found bindings qualify. Permission errors,
unsupported names, incomplete coverage, disconnected roots, unavailable parents and
reappearing files remain for review. IDs, curation and history stay offline; no image
bytes or Cherry receipts are removed. Ordinary indexing does not enable this cleanup. Missing-file
archival submits only reviewed IDs inside the observed canonical folder, with FIFO
admission and queued cancellation; it never approves a case-folded sibling folder.
Confirmed Native retirements update offline path bindings in the same transaction
as availability, including explicit removal, copy history archive, inventory,
duplicates and Pickler Copy undo. IDs/curation/FTS/receipts remain, and readers need
no repeated preparation after retirement. No physical identity is guessed for a
later online restoration; those remaining producer paths still require observation.
Legacy inventory preflight and page share one snapshot with no global-count scan.
`scripts/inventory_identity_selftest.py` covers prepared multi-batch retirement and
private leases. Known changing ingest batches retain exact coverage without repeated
full scans; other mutations still invalidate it normally. Validating the real
migration remains open. Folder spelling and portable Cherry data remain preserved.
[Windows supports case rules per directory](https://learn.microsoft.com/en-us/windows/wsl/case-sensitivity).

### Pickler review workflow

Open a folder for manual review, or use **Visual topics** to search indexed images
across folders. Start with a sample of 50. Scanning and checking boxes leave the
original files in place. **Applying decisions or closing Pickler executes confirmed
actions**, even if you saved a review first.

- **Visual topics.** Choose Topic or Character, give the filter a name and add
  tags or a reference image. Right-click a result to record feedback or skip it.
  Save examples only is on by default. Turning it off allows discard marks in
  the current set. Library searches only record feedback. Scores rank candidates
  for human review and are not probabilities.
- **Discover topics.** Open a new Topic and choose a scope, then Discover topics.
  No name, example, chat model or existing filter is required. It uses cached WD
  features or analyzes missing files, with the first frame for animations.
  A tag must score at least 35 on two distinct files. Character blocks apply.
  Draft tags, exceptions and the minimum score of a regular search are not applied.
  Results show counts and up to three examples. Tags present in at least 85% of
  images appear last. The initial list shows 20 tags. Search checks all tags,
  and Show all expands the list. Related tags are suggestions based on overlap among the
  strongest 12 tags per image and the first 200 listed tags. Select one tag to
  add to the draft. It remains unsaved and additional tags are alternatives.
- **Teach filter.** After scanning, check this option even if the threshold
  hides every match. Review up to 12 distinct, unlabelled images per round,
  alternating just below and above the cutoff when available. Right-click to
  vote or skip. Skips are deferred for this scan. Discard and transfer actions
  are disabled. Completing a round or leaving teaching updates scores from
  cached WD features. The scope, explicit exclusions and blocked characters
  still apply. Saved votes are separate from measured accuracy. Old examples
  need current features to affect similarity. Revisit the source with a normal
  scan, then rescan or start teaching. No LLM is required for this workflow.
- **Personalized filters.** Hover the example counts after scanning or finishing a
  teaching round. With at least 12 distinct current WD vectors per class, a local
  five-neighbour classifier is compared against the original scoring in four
  stratified folds. Identical vectors count once and conflicts are excluded from
  the comparison. Up to 128 examples per class are selected by content hash.
  At the scan cutoff (35 for a zero cutoff), the blend must reach 70% balanced
  accuracy, improve by at least five percentage points, and preserve sensitivity
  and specificity. These are initial selection rules, not accuracy guarantees.
  Related variants may still cross folds. Changing the display threshold alone
  does not refit the model. Votes persist, fitted models are rebuilt in memory.
- **Evaluate.** Start from a fresh scan (50 or 200 recommended). Scores are
  hidden during review. The panel includes eligible files below the cutoff,
  excluding duplicates by content and training examples for this filter.
  Explicit exceptions, blocked characters, required topics, skipped files and
  previously dismissed rows are outside the measured pool. Review with Present
  or Absent. See results lists mistakes and allows corrections. Change the
  minimum score in the summary to compare cutoffs on frozen predictions.
  This does not save a threshold, refit the model or rerun inference. Precision is
  TP/(TP+FP) and recall is TP/(TP+FN). A dash means an undefined ratio.
  Partial reviews may be biased. Reopen Evaluate to resume with labels stored
  separately by filter name and content hash. Use a new name for a different
  concept. Training ignores these labels. Later teaching on the same digest
  removes it from future evaluations. Use a fresh sample for final validation.
- **Characters.** Open the results in Pickler to curate them. Select a saved
  topic to require both matches. Ignore in other searches hides the character
  elsewhere while keeping direct searches available. Confirm examples from
  different artists. Similar appearance can produce false matches.
- **Describe in words.** The internal model receives only the description and tag
  instructions. Check suggested tags before saving. With the internal engine disabled,
  the legacy LM Studio integration expects one chat model on localhost port 1234.
  Basic vocabulary remains available offline. Notes are for personal reference.
- **Similar sets.** Find variants by composition, outlines and color. Archives
  are excluded. Sets, topics and character searches use only the first
  frame of each animation. Click an image to enlarge it or tick its box directly.
  Green protects, yellow moves to the chosen destination or picked, and red
  moves to discarded. Each mode remembers its own marks across sets. Right-click
  for a single image, a selection or an entire set. Check the count and destination
  before confirming. Undo batch restores the latest pending batch in this search.

#### Checking a new topic

Start with Discover topics on 50 images. Use a suggestion as a draft and
review the tag before saving. Discovery counts recurring WD tags, not distinct
semantic categories. A cached run still reads and hashes the files. It can
finish much faster without repeating model inference. Stopping keeps completed
cache entries. The next scan starts from the beginning.

To measure misses, choose Evaluate on a fresh scan and label images before
looking at the error summary. Keep unrelated sources for final validation.
For a local regression check on Windows run
`pwsh -NoProfile -File scripts/run_selftests.ps1 -Filter pickler`.
The discovery test uses synthetic images and checks both interface languages.

#### Save and resume

Choose **Sessions > Save session** in the viewer or **Save session** in Similar
sets. This manual checkpoint records the remaining file order, viewer position,
variant groups, selected variant, display settings and draft marks. It excludes
confirmed transfers, undo history and custom destinations. Check pending actions
before closing and reselect any custom destination before confirming a move.

Choose **Sessions > Resume session**, select a checkpoint and open Similar sets
to continue. Resuming replaces the current selection and undo history. It skips
missing files and entries whose image or caption identity changed. Resuming
never queues transfers. Keep both local databases outside version control.
Review checkpoints live in `data/pickler_sessions.db` and filters, examples and
cached features live in `data/visual_topics.db`.

#### Manual decisions and transfer safety

In Pickler, choose Move, Copy, or Discard in the sidebar and use the main button
to mark the displayed image. D also marks an image for discard. Ctrl+Z removes the
latest pending mark. Apply decisions or close Pickler to run the marked actions in order.
Pickler transfers run in a single worker on Windows. Image and same-stem caption
are pinned, copied through verified durable
temporaries and published without overwriting existing names. Move/discard retain
the curated ID; explicit identical-byte Copy creates an independent ID with the
initial tag associations, sources, rating, category definitions and generation.
Later association/rating edits remain per copy; tag taxonomy is shared as before.
Native approval reserves source/destination aliases before publication; inventory
cannot archive or register pending paths. FTS, identity and receipts commit
together. Preparation backs up Native before additive schema; reads create none.
Undo refuses occupied original names, changed bytes/captions and changed copy
curation. Copy undo retains its ID and curation offline while removing only the
verified redundant files with the original pinned. Interrupted operations have
a manual recovery review: restore a pending source while preserving current
curation, or resume verified copy undo. Confirmed Native transfers are retained.
Recovery reads at most 100 entries from a bounded directory scan and reports
incomplete review; it never represents that prefix as a complete inventory.
Previews use the shared bounded asynchronous decoder, and closure waits for
actual worker completion without GUI joins. Receipts are historical acknowledgments;
filesystem publication and SQLite remain separate, journaled operations.

Pickler accepts one verified active identity even when older offline identities
share its path. If `transfer_source_digest_changed` appears, the file's SHA-256
differs from the library's recorded source version and the transfer stops before
publication. Review and reconcile the current content while retaining earlier IDs
and curation offline, then retry from a fresh selection. The error alone does not
identify which tool caused the disagreement or when it began.

Portable Cherry catalogs/receipts are never rewritten or removed. Live Windows
and Cherry validation remains open.

## License

Business Source License 1.1 — free for non-commercial use.  
Commercial use requires a separate license. See [LICENSE](LICENSE) for details.  
Converts to MIT on 2030-04-18.

### Local inference for Pickler and Dataset Tagger

Settings → Local inference scans ~/.lmstudio/models for main GGUF files. Select
a first shard or browse elsewhere. Check the suggested mmproj before vision use.
Save stores paths, device, context and idle timeout locally in data/local_llm.json.
Save and test also starts the server. Disable unloads it and restores the external
default. Dataset Tagger → Internal selects panopticon://internal and loads the model.
Reselect Internal after changing models. Pickler uses the engine only for descriptions.
WD scans and similarity grouping run independently.

This Windows installation uses the llama.cpp b13638 CUDA 13.5 server, its DLLs and
CUDA runtime in models/llama-server/b13638-cuda-13.5/ (local only, excluded from Git).
Provision these binaries separately on a fresh checkout. Model files are read in place.
The process lifecycle is adapted from Rena. Each running application manages its own
memory. Choose CPU or a specific CUDA device when other processes occupy the GPUs.
Requests are serialized, use a temporary key and loopback port, and release the model
after the configured idle period. There is no cross-application GPU scheduler.
Run scripts/local_llm_selftest.py for isolated tests without a real GGUF.
