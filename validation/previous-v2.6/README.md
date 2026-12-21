# v2.6 validation evidence

Current evidence belongs to files at this directory root:

- `unit-tests.json` and `unit-tests.txt`: final full regression result.
- `source-sha256.json`: frozen source/web/test/catalog inventory for that run.
- `style-library-validation.json`: two actual authenticated local API → queue → worker → FFmpeg renders. Captures profile/GOP, captions, exact audio equality, measured timing, scene palette/reset checks, idempotency and credit accounting.
- `visual-review.json`: frames inspected at 2, 6, 10 and 14 seconds with bounded observations.
- `browser-review.json`: controlled UI test scope and the concrete live-browser access limitation.
- `release-validation.json`: consolidated outcome and remaining work.

The new media is in `demo/AI-Reels-Studio-v2.6-*`, with MP4, SRT, project JSON and scene manifests. `MANIFEST.json` inventories every shipped file except itself.

## What was and was not established

The two new videos have the same 16.7-second timeline and complete English offline narration. Applying two scene palettes changed actual sampled video pixels. A reference-only scene and the following unselected scene retained identical sampled pixels; decoded AAC audio was byte-identical across both videos. These checks do not measure natural voice quality, manual word alignment or arbitrary semantic matching.

UI tests run actual scripts with controlled DOM/network responses, including stale responses, selection edits, reordering, recipe clearing, Viewer roles, muted audio and old-preview binding. The connected browser setup timed out. A cloud browser could not reach the executor's local preview server. Actual desktop/mobile layout QA is therefore pending; responsive CSS is not proof of that QA.

No real provider/GPU inference, social post, live charge, SMTP delivery, cloud storage write or public deployment was part of this release's validation.

## Historical records

`previous-v2.5/` preserves the prior visual/sync evidence. Earlier folders retain their original release scope. Historical four-minute media and PostgreSQL results were not rerun as new v2.6 evidence. The current regression suite retains the 1–240-second limits, frame/voice preservation and existing subsystem tests. Optional rehearsal scripts remain available for the target deployment.
