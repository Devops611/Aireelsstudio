# v2.5 validation evidence

Current evidence is scoped to the files at this directory root:

- `unit-tests.json`: final regression run and frozen source hash; no skipped cases.
- `source-sha256.json`: code, web assets and test file hashes covered by that run.
- `visual-sync-validation.json`: three actual authenticated local API → queue → worker → FFmpeg renders, output probes, caption preservation, visible subject boundaries, idempotency/billing and paired decoded-audio equality.
- `visual-review.json`: sampled visual inspection of the final storyboard MP4 and explicit review limits.
- `release-validation.json`: consolidated result and remaining work.

`demo/` at the project root includes the v2.5 media, exact project JSON, subtitles and scene manifests. Files with earlier release numbers are historical comparisons. `MANIFEST.json` at the project root inventories all release files except itself.

## Evidence limits

The current media acceptance renders use the local English voice. No external text/image/video provider, rented GPU, live publishing API, payment provider or production deployment was exercised. Tests for those subsystems use local fixtures where applicable. Paired audio equality means both compared decoded tracks are byte-identical; it does not establish pronunciation or natural voice quality. Intermediate worker audio files are cleaned after completion; source PCM preservation is covered by renderer regression tests.

Auto-selected visuals are limited keyword-based procedural illustrations requiring review. The report verifies consistency with saved choices and timestamps, not arbitrary semantic correctness. Offline phrases remain estimated; Whisper transcription is not forced alignment. The UI was checked through controlled DOM and HTTP tests, not a rendered mobile browser.

## Historical evidence

`previous-v2.4/` contains the unchanged receipts that shipped with v2.4, including model/GPU bridge and database rehearsals. `previous-v2.0/` through `previous-v2.3/` retain earlier records. Historical pass counts, PostgreSQL results and four-minute media renders were not rerun as new v2.5 evidence. The current duration tests retain the 1–240-second policy and test boundary behavior; the new end-to-end demos are 7.766667, 17 and 16.7 seconds.
