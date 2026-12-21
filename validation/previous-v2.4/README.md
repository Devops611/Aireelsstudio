# v2.4 validation evidence

Start with `release-validation.json` and [the release notes](../RELEASE.md).

The full suite passed **492 unittest cases**, with no failures, errors or skips.
The 139 files in `source-snapshot.json` stayed unchanged during the invocation.
`scripts/check_postgres_v24.py` ran independently and is covered by the database
receipt rather than that suite snapshot. The package manifest covers it.

The new UI wrapper contains ten production-JavaScript contract groups using
controlled DOM/network doubles. Those groups are included in the unittest
count. This is not rendered-browser verification.

`model-connection-acceptance.json` records real HTTP, the portable worker
process, queue, offline English voice, FFmpeg and MP4 download. Its direct
fixture produced 17.0 seconds exact (510 frames); its native Ollama bridge
fixture produced 7.766667 seconds natural (233 frames) under a 17-second cap.
Both are 1080 × 1920/30fps H.264 + AAC, preserve full narration and provenance,
and have at most two-second keyframe gaps. Four sandbox credits were captured;
zero remain reserved. `bridge-preview.png` is an actual video frame.

`model-database.json` records 27 model cases repeated on PostgreSQL 16.2, eight
concurrent initializations, populated 36→39 and 39→39-table migrations, an actual
v2.3 SQLite upgrade and separate-process bridge protocol checks. These 27 cases
are not additional unique tests beyond the 492.

`duration-render.json`, `pacing-render.json` and `meta-normalization.json` are
controlled-media receipts from the full suite; their cases are included in its
count. Prior four-minute comparisons are under `previous-v2.3/`.

Inference used deterministic local HTTP fixtures. No paid API, real GPU model,
Kaggle session, external message, real charge, live social post or hosted
deployment is claimed. Notebook syntax, empty outputs, disabled startup
defaults and safe extraction were checked locally. Runtime and hardware
compatibility remain operator checks.
