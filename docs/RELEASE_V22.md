# AI Reels Studio v2.2.0 — Custom Duration Video Studio

Release date: 14 December 2026 (Asia/Dhaka).

## Outcome

Users can choose any whole-number video duration from **1 to 240 seconds**. One complete script becomes one continuous portrait video. Four minutes is the maximum capacity; shorter custom lengths and standard presets are available throughout the creator and production workflows.

This cumulative package builds on v2.1. It preserves accounts, teams, rendering, billing, drafts, social connections, publishing adapters, automation and recovery tooling. It is a runnable private-pilot build.

## Changes

- Shared server limits: 240 seconds, 30 fps, 12,000 script characters, 40 scenes and 300 characters per scene. Browser controls and API validation use the same capacity.
- Complete-script preparation splits at paragraph, sentence and word boundaries. It never silently removes narration. Ambiguous storyboard mappings, oversized words and over-capacity inputs return clear errors.
- The Creator and dashboard provide presets plus custom seconds, approximate narration estimates, editable scenes and server credit quotes. Prepared scripts and quotes are invalidated when their relevant inputs change.
- Batch production, Director, strategy, campaign and Agent approvals preserve the chosen duration when they enter the durable render queue. Director templates and fixture-tested AI requests use duration-aware narration budgets.
- The worker synthesizes all narration and measures 48 kHz PCM samples before visual encoding. A script that cannot fit returns the minimum required duration, stops before visual rendering, and releases reserved credits.
- Explicit targets allocate exact integer frame counts. Scene minimums remain respected; remaining frames extend visual time. Audio is assembled once and encoded once, avoiding accumulated scene AAC timing drift.
- Final decoded frame count, frame rate, audio duration, video duration and MP4 container duration are checked before success and credit capture. 240 seconds corresponds to 7,200 frames.
- The encoder keeps a maximum two-second closed GOP; scene boundaries can add keyframes. Total video length and encoding keyframe interval remain separate concepts.
- Long scene text now uses adaptive font sizes and wrapping in a bounded region above captions. Wide tokens, Bengali combining characters and opening zoom were checked with actual rendered glyph pixels.
- Completed output includes target and measured timing metadata, complete SRT captions and an internal scene manifest with frame start/end positions. Creator and batch pages provide Scene JSON downloads.
- Authenticated /creator is an alias for the full creator. Existing /index.html links continue to work.

## Executed validation

| Check | Observed result |
| --- | --- |
| Complete automated suite | **370 passed**, zero failures/errors/skips; 72.992 seconds. |
| Custom 17-second render | 1080×1920, H.264/AAC, 30 fps, 510 frames; audio/video/container each 17.000 seconds. |
| Maximum 240-second render | 1080×1920, H.264/AAC, 30 fps, 7,200 frames; audio/video/container each 240.000 seconds. |
| One script through the full pipeline | 420 original words prepared into 10 scenes, rendered and compared against the complete SRT; no words lost. |
| Raw keyframes | Maximum observed gap 2.000 seconds, including the final keyframe-to-end interval. |
| Audio | 48 kHz stereo AAC; every narration PCM sample preserved before mixing. |
| Fit failure | A one-second target needing eight seconds was rejected; no output video accepted and no credits captured. |
| Billing | 11 credits captured for two successful demos; zero left reserved after the failed-fit job. |
| UI | Eight actual-JavaScript/DOM contract groups plus real HTTP routes, permission and duration checks. |
| Readability | Eight real FFmpeg glyph bounds checks, including 300-character wide input, Bengali and maximum opening zoom. |

The new full-suite cases cover all integer Director durations in English and Bengali, 239/240/241 boundaries, malformed targets, Unicode transport over 50 KB, full narration preservation, timeline minimums, 40-scene quotes/reservations, stale UI responses, target-sensitive idempotency and safe legacy retries. Existing account, team, billing, storage and publishing protocol regressions also pass.

The four-minute demo has **146.40025 seconds of measured speech**. Visual holds fill the remaining time. The selected target controls complete video length; it does not invent narration or silently accelerate it. All actual voice checks in this acceptance run use offline English speech. Bengali text layout and template handling are tested; offline Bengali speech requires the documented eSpeak installation.

Receipts: validation/release-validation.json, validation/custom-duration-validation.json, validation/unit-tests.txt and validation/layout-bounds.json. The small demo is in demo/; the full four-minute MP4 is also supplied as a separate download to keep the source ZIP compact.

## How to use

1. Install the documented Python and FFmpeg/voice/font dependencies and start gateway.py, or use the included development Compose profile.
2. Sign in, open Creator or Create reel, and choose an integer number of seconds from 1 to 240.
3. Paste one complete script. Prepare scenes, review the approximate narration estimate, adjust visuals or timing minimums, and obtain the credit quote.
4. Queue the render. If measured speech cannot fit, edit a copy with a shorter script or a larger valid duration. Retrying the same immutable job retains its existing target.
5. Review and download the MP4, SRT and scene JSON. Publishing remains a separate explicitly approved workflow.

## Upgrade and compatibility

No SQL schema migration is needed. Stop existing gateways and workers, preserve the original state and keys, then start the cumulative release against the same state. Do not mix old and new worker versions during upgrade. Ready legacy media remains available. Omitted/null target_seconds retains automatic timing under the hard four-minute cap; old queued or retried input is validated before new completion.

The obsolete MAX_TIMELINE_SECONDS setting cannot raise the cap. RENDER_TIMEOUT_SECONDS is the separate worker processing timeout, default 1,800 seconds. Frame-based targets do not promise a particular processing speed on every host.

Cost remains one credit per scene plus one additional credit per procedural 3D scene. No per-second charge was added. Preparation estimates are local heuristics; actual synthesized narration is the final timing authority.

## Remaining limits

Platform-specific publishing rules remain in force. In particular, Facebook Page Reels keeps its 3–90-second adapter check and will block a four-minute upload. The studio does not shorten the file or change a destination's policy. TikTok/X upload adapters remain pending as in v2.1.

Native HyperFrames execution remains an integration boundary; scene-manifest.json is an internal format. Online AI/TTS, live social credentials and public deployment were not exercised here. The UI has DOM/request and HTTP coverage; a rendered-browser test was not performed. PostgreSQL migration and hosted deployment receipts retained from v2.1 are historical; no fresh hosted/production certification is claimed.
