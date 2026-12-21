# v2.7 validation evidence

Files at this directory root describe the current release. `previous-v2.6/` and earlier folders retain historical scope.

- `unit-tests.json` / `unit-tests.txt`: final full regression result.
- `source-sha256.json`: exact tested code/web/test/catalog inventory and digest algorithm.
- `workbench-acceptance.json`: real local API, durable draft, media upload, render worker, export, idempotency and sandbox accounting result.
- `media-library.json`, `studio-draft.json`, `video-capabilities.json`: acceptance fixture receipts, not live customer records.
- `visual-review.json`: eight sampled output frames, with bounded visual observations and no audio listening claim.
- `browser-review.json`: actual browser limitation and controlled DOM/network scope.
- `iteration-notes.json`: first-gate corrections and the draft replacement bug fixes.
- `release-validation.json`: consolidated capabilities, measurements and remaining work.

The current technical demo is `../demo/AI-Reels-Studio-v2.7-Imported-Media-Demo.mp4`. Its reference screenshot is input media, not a dashboard screenshot from the updated application. Imported media regression tests also exercise synthetic narration/source-tone isolation and held-frame pixels. No provider inference, real social post, live charge or public deployment was performed.

The current regression suite retains four-minute boundaries and all previous subsystems. Historical 240-second media and PostgreSQL rehearsals were not rerun as fresh v2.7 evidence. Reproduce the local acceptance with `python scripts/verify_workbench.py --output ./validation-local`. Run the suite with `python -m unittest discover -v` after installing dependencies.
