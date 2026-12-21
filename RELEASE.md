# AI Reels Studio v2.7.0 — Studio Workbench

Release date: **17 December 2026 · Asia/Dhaka**  
Status: **Runnable private-pilot build. Local automated rendering validated; real-browser layout review pending.**

## What changed

The default authenticated Studio now follows the supplied editor reference: a narrow panel rail, asset/script controls on the left, completed-video preview in the center, a linked scene timeline below, and Director / export review on the right. Existing workspace administration remains at `/dashboard`; the classic creator remains at `/creator`.

This release adds real uploaded visual composition and durable authoring state. It preserves the existing complete-script renderer, narration timing, 630-recipe style catalog, text-model connections, GPU text bridge, billing, team and publishing foundations.

| Area | Working behavior |
| --- | --- |
| Library | Authenticated PNG/JPEG/MP4/MOV/WebM imports, search/filter, source previews and scene assignment. |
| Composition | Cover/contain, video source start, muted source audio and final-frame holding for short clips. Still images hold across the scene. |
| Timeline | Linked visual/narration scene reorder, selection, minimum duration, zoom, undo/redo, generated music/effect/caption lanes and matching-render seeks. |
| Drafts | Durable workspace storage, explicit first save, subsequent autosave, optimistic revisions, conflict copies and preservation before New/Open/Edit copy. |
| Director | Existing template or connected text-model storyboard generation in the right panel. Actual queue state and available cancel/retry actions. |
| Review | Preparation/fit/media/audio/caption checks and current credit quote before queue submission. Actual MP4, SRT and scene-manifest downloads. |
| Integrity | Immutable media binding, workspace ownership, source hashes, bounded decoding, attempt-local media copies and completion receipt validation. |

Visual and narration move together. Changing the authored scene immediately detaches editor seeking from an older MP4. Timing is labeled untimed, estimated or measured according to the available evidence.

A focused review found and fixed two draft replacement races: copying an already selected render could autosave over an unrelated draft, and edits arriving during a preservation save could be lost by New/Open. The current implementation preserves those edits, aborts replacement when necessary, and starts successful Edit copy as a separate draft even when content is identical.

## Actual verification

**625 tests passed; 0 failures, 0 errors, 0 skipped.** The final suite took 133.63 seconds in this environment. This is one run, not a performance benchmark. The 808-file code/web/test/catalog snapshot was unchanged during the run.

Source snapshot SHA-256: `b13f9eb39027a1396b33649c300ab639617af823022c1adc50b2b9bc66a1a9d3`.

The new client suite executes the actual authoring controllers against a controlled DOM/network and checks ten groups: timing honesty, media binding, linked reorder, revision/autosave behavior, conflict copies, undo/redo, matching-render seeking, same-render copy isolation, preservation-save rejection/races, and Viewer access. It is not browser pixel evidence.

The real local acceptance rehearsal used the authenticated API, isolated test account, database draft save/reopen, uploaded image and video, queue, worker and FFmpeg. It submitted the same idempotency key twice and created one job. Three sandbox credits were captured once; zero remained reserved.

| Measured demo property | Result |
| --- | --- |
| Final duration | 13.033333 seconds |
| Frames / rate | 391 frames / 30 fps |
| Picture | 1080×1920, H.264, portrait 9:16 |
| Audio | AAC, stereo, 48 kHz; decoded RMS -18.415 dBFS |
| Largest keyframe gap | 2.0 seconds |
| Narration / captions | Complete authored narration and caption words retained |
| Media | Reference still, imported workflow clip, built-in publishing illustration |
| Demo SHA-256 | `ed884647ffafd106d0d3486b0814b25376589bdfb4ab7324525dbdd85444a7ed` |

Focused media regression tests additionally compared the narration PCM, excluded the source clip's test tone, checked held-frame pixels and rejected tampered source/receipt data. Eight sample frames from the acceptance demo were inspected with Video Tool: media, headline and caption regions were visible. No perceptual listening or pronunciation review was performed.

The reference screenshot is an input in the technical composition demo. **That demo is not a screen recording of the newly implemented workbench and is not generative cinema.**

## Current scope and remaining work

- One script produces a final video of **1–240 seconds**, up to 40 scenes, with 12,000 total script characters and 300 narration characters per scene. Natural mode uses a maximum; Exact mode fills the target when the full measured voice fits.
- Current output is **9:16**. The reference image's landscape format and six-minute timeline do not change the agreed four-minute capacity.
- The timeline edits linked scenes. Independent audio file imports/trims, arbitrary layer timing, a live composition preview, 16:9 export, comments and shared review links remain planned.
- Existing model connectors generate text/storyboards. Native Kling/Runway-style image/video generation requires a separate provider or GPU video adapter and was not implemented or called here.
- Source video audio is deliberately muted. Music and cut effects remain generated. A selected style recipe does not regenerate the source pixels or native recipe geometry.
- The connected-browser tool timed out; no current Studio page was visually reviewed. Desktop/mobile layout, real drag/drop, browser media playback and accessibility review remain manual gates.
- This build was not publicly deployed. No live social publication, provider charge, SMTP delivery or cloud storage write was part of validation. Historical evidence keeps its original version scope.

## Upgrade and operation

Use the Linux/Python or Docker setup in README. The source ZIP excludes runtime state, databases, credentials, caches and the local test virtual environment. A new local installation uses SQLite, private file mail, offline voice and sandbox credits.

For an upgrade, stop gateway/workers and take a backup before using the existing `STUDIO_STATE`. Startup adds `studio_drafts`; existing project data retains its prior meaning. The current migration inventory contains 40 tables. SQLite encrypted-backup tests restore drafts and original media bytes. A live PostgreSQL migration was not rerun for v2.7.

Uploaded assets are workspace-owned files within `STUDIO_STATE`. All gateway/worker instances must share durable state storage. Asset deletion, draft deletion and a history/restore UI remain backlog items.

## Included materials

- Full application, tests and local acceptance script: `scripts/verify_workbench.py`.
- Complete Bengali workflow and prioritized professional-studio plan: `docs/STUDIO_V27_GUIDE_BN.md`.
- API and receipt contract: `docs/API_V27.md`.
- Current evidence under `validation/`; predecessor evidence under `validation/previous-v2.6/`.
- Current MP4/SRT/project/scene manifest and source fixtures under `demo/`.
- `MANIFEST.json`: complete file byte hashes and modes, excluding itself.

The next implementation priority after real-browser review is the **generative video adapter and Director shot-planning workflow**, with explicit provider costs, asynchronous job handling, scene review and imported-asset handoff.
