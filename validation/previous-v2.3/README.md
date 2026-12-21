# v2.3 validation evidence

Start with `release-validation.json` and [the release notes](../RELEASE.md).

The final full suite passed **414 unittest cases**, with no failures, errors or
skips, in 77.323 seconds. `source-snapshot.json` identifies the 121 source files
whose hashes remained unchanged during the run. The two UI cases each contain
eight Node contract groups; those groups are not added again to the test count.

`pacing-validation.json` records the actual authenticated HTTP, durable queue,
offline English voice, FFmpeg and download pipeline. It rendered the same short
and long scripts in exact and natural modes, preserved every script/SRT word,
checked frame counts and media timing, and verified credit release for a failed
one-second request in both modes. Four successful outputs captured 24 sandbox
credits, with zero reserved afterward.

`final-artifact-checks.json` records an additional inspection of all four outputs
with the final frozen code's stream-duration and queue receipt rules. It also
checks that the source still matches the full-suite snapshot.

`pacing-render.json` is the focused controlled-PCM/real-FFmpeg receipt. Its tests
are already part of the full-suite count. `natural-preview.png` is an inspected
frame from the actual short natural demo; it is not a browser screenshot.

Short exact and natural MP4s, all current scripts/captions/manifests and historical
fixtures are under `../demo/`. The two long v2.3 MP4s are supplied separately to
keep the source ZIP compact. Their sizes and hashes are in the pacing receipt.

Pre-render reports are heuristic. Completed narration duration includes pauses
inside synthesized voice clips, while added holds measure extra timeline padding.
The natural videos are shorter than their selected upper limits by design.

Receipts in `previous-v2.2/`, `previous-v2.1/` and `previous-v2.0/` are historical
and retain their original text. PostgreSQL migration, prior concurrent-worker
and recovery rehearsals were not repeated for this schema-neutral release.

No live provider delivery, real social post, charge or hosted deployment is
claimed. UI state/HTTP tests are not rendered-browser testing. Native HyperFrames
execution remains pending.
