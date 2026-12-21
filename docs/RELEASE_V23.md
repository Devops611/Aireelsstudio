# AI Reels Studio v2.3.0 — Narration Pacing & Fit

Release date: **15 December 2026 · Asia/Dhaka**

Status: **Runnable private-pilot build with local end-to-end validation.**

## Outcome

Users can choose **Exact length** or **Natural narration** for one complete script, with a selected length or maximum from **1 to 240 seconds**. Exact mode retains v2.2 behavior. Natural mode ends after the full measured narration and required scene timing, without filling the unused target with visual holds.

In the current long-script comparison, both modes preserve **147.438312 seconds of narration audio**. Exact mode renders **240 seconds**. Natural mode renders **153.666667 seconds**, removing approximately **86.333333 seconds of added target padding** while retaining all narration, captions and scene minimums. The four-minute exact output remains supported.

## Changes in this release

- Added strict `pacing_mode: "exact" | "natural"` to the shared project policy, durable queue, Director, batch, strategy, campaign and Agent render paths.
- Added mode controls and Exact/Maximum duration labels to the creator, dashboard, batch and planning pages. The unchanged range is 1–240 seconds.
- Added a quantitative **heuristic** fit report beside Queue: narration estimate, combined per-scene requirements, projected output and visual hold, suggested target when within the cap, and per-scene detail.
- Combined timing uses the larger of each scene's narration plus tail or its manual minimum. Likely-overflow output/hold values are null. Suggestions above 240 seconds are omitted rather than clamped into an insufficient target.
- Added **measured** completion totals and per-scene narration/hold timing to project results and the internal scene manifest.
- Natural mode preserves complete narration, 0.55-second scene tails, manual minima and frame rounding, with a one-second output floor. It never changes the selected voice speed or rewrites the script.
- Director planning budgets now account for speaking speed and pacing mode.
- Configuration edits invalidate stale fit reports and quotes. Pacing is part of immutable render identity; changing it requires a new request key/copy.
- Added scoped Edit copy recovery links for failed batch/dashboard renders. New copies preserve their mode; old copies reset to exact.
- Worker/queue completion rejects mismatched modes, exceeded selected limits, malformed reports and unnecessarily padded natural output before promotion or credit capture. Natural audio cannot exceed its selected maximum even by the otherwise tolerated one-sample synchronization margin.

## Measured video evidence

All four outputs were created through the real authenticated HTTP gateway, durable queue, offline English voice and FFmpeg. Each has 1080 × 1920 portrait video at 30 fps, H.264 video, 48 kHz stereo AAC audio, and keyframe gaps of at most two seconds. Audio, video and MP4 container durations agree.

| Selected value | Pacing | Actual output | Frames | Narration audio | Added visual hold | Scenes |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 17 seconds | Exact | 17.000000 s | 510 | 7.725250 s | 9.274750 s | 1 |
| 17-second maximum | Natural | 8.300000 s | 249 | 7.725250 s | 0.574750 s | 1 |
| 240 seconds | Exact | 240.000000 s | 7,200 | 147.438312 s | 92.561688 s | 11 |
| 240-second maximum | Natural | 153.666667 s | 4,610 | 147.438312 s | 6.228354 s | 11 |

The two modes preserve the same script and SRT words in each pair. The natural comparison is shorter because unused target padding is omitted. Narration audio includes pauses already inside synthesized clips; this release does not remove those pauses. Long manual scene minima can still create long visual holds.

The exact 17-second output also has the same SHA-256 as the v2.2 short demo, providing concrete evidence that the default rendering path is unchanged for that fixture.

Two one-second overflow requests, one per mode, failed before visual output. Both reported a six-second minimum, kept the complete script, and captured zero credits. The four successful outputs captured **24 sandbox credits** in total; no reservations remained afterward. No real charge or social post was made.

## Verification

- **414 automated tests passed** in **77.323 seconds**; zero failures, errors or skips. The 121 source files in the test snapshot remained unchanged during that run.
- **44 additional cases** cover pacing policy, measured render timing, queue acceptance, real HTTP propagation and client behavior. These are included in the 414 total.
- The two JavaScript unittest wrappers execute eight contract groups each. They use actual production JavaScript, DOM doubles and, for new pacing cases, reports from the actual local Python preparation implementation. This is not a rendered-browser verification.
- Real controlled-media tests preserve every PCM sample and caption word, retain manual scene minima, and exercise the natural one-second output floor.
- Boundary tests cover 239/240/241 seconds, invalid mode/type values, combined speech/minimum overflow, exact 25% hold classification, one-sample audio overflow, legacy requests, changed-mode idempotency and credit protection.
- End-to-end media acceptance completed in **290.03 seconds** on this runtime. This is an observation of this run, not a throughput or SLA claim.
- All four completed artifacts were rechecked with the final frozen timing and queue validation code before packaging.

Receipts are in `validation/release-validation.json`, `validation/pacing-validation.json`, `validation/unit-tests.json`, `validation/unit-tests.txt`, `validation/final-artifact-checks.json` and `validation/pacing-render.json`. The small exact/natural videos are included in `demo/`. Both long MP4s are supplied separately; their scripts, captions, manifests and SHA-256 values are included in the package.

## Use the new workflow

1. Start the app using [README.md](README.md) and sign in.
2. Open Creator or New reel. Choose Exact length or Natural narration and enter 1–240 seconds.
3. Paste the full script, prepare scenes, and review estimated pacing beside the server credit quote. Estimates do not guarantee measured voice fit.
4. Render and review the measured completion report. Download MP4, SRT and scene JSON. To change a failed script's timing, edit a copy; Retry preserves it.

API details: [docs/API_V23.md](docs/API_V23.md).

## Compatibility and limits

Missing pacing mode defaults to exact. Existing explicit targets keep their exact behavior. Existing omitted/null targets keep legacy automatic timing and the global 240-second cap. Natural mode requires an explicit maximum. No SQL table or column was added; stop all old gateway and worker processes when upgrading, following the existing backup/upgrade procedure.

The current demos use offline English narration. Bengali script preservation, layout and planning have tests; real Bengali speech needs eSpeak/eSpeak NG or a configured compatible voice provider. Preparation is text/speed based and does not run a separate voice-preview job.

Existing account, team, billing, storage and publishing code remains in this cumulative release. Live provider credentials were not supplied. Connected AI, online TTS, live social uploads, real payments, SMTP delivery, S3 writes and hosted deployment were not exercised. TikTok/X upload adapters and native HyperFrames execution remain pending. Destination-specific publishing limits are unchanged; the studio's 240-second maximum does not override them.

Older PostgreSQL, recovery and hosted-pilot receipts remain in explicitly named historical folders. This release does not claim a fresh PostgreSQL migration or production deployment test. The working local build is not a public SaaS launch.

