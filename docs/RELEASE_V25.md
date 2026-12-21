# AI Reels Studio v2.5.0 — Visual Direction & Narration Sync

Status: **Runnable private-pilot build with real local media acceptance.**

## Outcome

v2.5 addresses the concrete mismatch in the previous demos: narration about
connections, models and video creation was accompanied by repeated grids,
moving dots and full paragraphs. Scenes now carry a chosen illustration
subject and a short headline. The renderer keeps essential content visible
while the complete narration plays, and caption timing reports distinguish
estimated phrases from provider word timestamps.

The release adds a bounded local illustration vocabulary, not arbitrary AI
imagery or footage generation. The user can choose a subject, review an
automatic suggestion and inspect the completed presentation report.

Setup and workflow: [README.md](README.md). Request/report contracts:
[docs/API_V25.md](docs/API_V25.md). Implementation checklist and remaining
work: [docs/VISUAL_SYNC_TODO_BN.md](docs/VISUAL_SYNC_TODO_BN.md).
The prior release is preserved in [docs/RELEASE_V24.md](docs/RELEASE_V24.md).

## Implemented changes

| Area | Resulting behavior |
| --- | --- |
| Scene direction | Optional `visual_kind` plus an editable headline of up to 72 characters survive preparation, quote, queue, rendering, manifest and Edit copy. |
| Local illustrations | Idea, workflow, model, voice, video, publishing, analytics, education, nature and neutral typography. Artwork is rendered at 1080×1920 and stays inside a reserved area. |
| Automatic suggestions | A bounded English/Bengali keyword vocabulary supplies suggestions with `needs_review: true`. Unsupported subjects use typography. Explicit storyboard kinds take priority. |
| Batch and reference behavior | Batch no longer cyclically replaces planned visuals with arbitrary geometry. Reference styles influence the palette rather than overriding subject or transition. |
| Essential visibility | Subject and headline are present on the scene's first frame and remain through the final spoken word. Transition choices affect secondary accents instead of fading essential content to black or sliding it away. |
| Audio-reactive illustration | The voice waveform follows actual per-frame narration PCM measurements; padded holds produce a flat waveform. |
| Caption gap fix | Absolute word intervals preserve pauses. A word beginning at 0.8 seconds is no longer highlighted at 0.2 seconds merely because the preceding word lasted 0.2 seconds. |
| Honest caption precision | Offline/native estimated timing changes a karaoke request to plain phrase captions, with provenance and warnings. Word-timestamp paths keep their stated source. |
| Original words | Invalid/mismatched source timestamps fall back to estimated timing without replacing or dropping original script words. Captions-off still exports a complete SRT. Phrase grouping also avoids a lone final word where rebalancing is possible. |
| Completed receipt | `visual_sync` records selected presentation, frame bounds, caption mode/source, phrase times and added-hold ratio. Queue completion checks it against the actual project. |
| Pacing defaults | Fresh Creator/dashboard projects choose Natural narration. Saved modes are retained, and omitted API modes still use exact behavior. |
| Legacy 3D and billing | A cube/torus remains active when the semantic kind is Auto/absent. An explicit semantic subject overrides it. The additional 3D credit applies only when that geometry is actually selected. |

The root cause and correction are separate from cumulative A/V drift: the
measured timeline and complete narration preservation from earlier releases
remain intact. This update changes presentation and caption interval handling.

## Final local media acceptance

`scripts/verify_visual_sync.py` completed its final authenticated local
gateway → queue → worker → FFmpeg rehearsal in **49.731 seconds**. It created
three actual videos and downloaded their MP4, SRT, project and manifest files.
That elapsed time describes this run; it is not a general rendering-speed
benchmark.

| Output | Selected policy | Actual duration | Frames | Added-hold ratio | Subjects |
| --- | --- | ---: | ---: | ---: | --- |
| Same-Script-Natural | Natural, maximum 17 seconds | 7.766667 s | 233 | 14.3576% | Workflow, model |
| Same-Script-Exact | Exact, 17 seconds | 17.000000 s | 510 | 60.8732% | Workflow, model |
| Storyboard-Demo | Natural, maximum 30 seconds | 16.700000 s | 501 | 13.6856% | Idea, model, voice, publishing |

All three outputs were independently measured as:

- **1080×1920, 30fps, H.264 video with AAC audio.**
- **48 kHz stereo**, with matching measured video, audio and container duration.
- A maximum measured keyframe gap of **2.0 seconds**.
- Complete original narration text and SRT wording.
- Nonzero decoded audio, with effective plain/estimated captions appropriate
  to the offline/native voice path.
- Internally consistent subject, caption and frame receipts, including
  subject visibility at scene starts and the last narration-occupied frames.
- Eight captured sandbox render credits and zero remaining reservations.

The two same-script controls use the previous demos' scripts and settings.
Their decoded audio is **byte-for-byte identical** to the corresponding v2.4
baseline audio. This is evidence that the presentation update did not change
those audio mixes. It is not a listening assessment or a claim about every
voice/runtime combination.

The Exact control deliberately retains its long holds to fill 17 seconds.
The Natural control finishes after narration and required scene tails. The
comparison makes the pacing choice visible without altering the words or
silently changing the requested policy.

The media receipt and file hashes are in
[validation/visual-sync-validation.json](validation/visual-sync-validation.json).
The actual outputs are:

- `AI-Reels-Studio-v2.5-Same-Script-Natural.mp4`
- `AI-Reels-Studio-v2.5-Same-Script-Exact.mp4`
- `AI-Reels-Studio-v2.5-Storyboard-Demo.mp4`

Each has a matching SRT plus `-project.json` and `-manifest.json` evidence.

### Timestamped visual inspection

Final Storyboard-Demo frames at **0, 6.6667, 10 and 13.3333 seconds** showed,
respectively, the bulb, model chip, microphone/waveform and calendar. These
match the four explicitly authored narration subjects. Headline, artwork
and captions occupied separate areas, and the first frame was visible
without an entrance blackout.

This inspection concerns those sampled frames against the supplied script.
The automated contrast check establishes visibility, not semantic accuracy.
No human listening or manual word-onset reference assessment is claimed.
See [validation/visual-review.json](validation/visual-review.json) for the
scope of the frame review.

## Regression verification

**544 tests passed, with zero failures, errors or skips**, in the final
**114.881-second** frozen-source run. The captured **145 code/web/test files**
remained unchanged during execution. The source snapshot SHA-256 is
`e74756ae83fca7c2c4b2ef09c85fda2800b67a752b9c62b609c8da819b5f2eb0`.

The authoritative receipt is
[validation/unit-tests.json](validation/unit-tests.json); the accompanying
source inventory identifies the checked files. Documentation and
package inventory generation are separate from that code snapshot.

The regression scope includes visual subject/headline preservation, legacy
3D precedence and credits, English/Bengali keyword boundaries, illustration
safe zones, first/last-frame visibility, actual H.264 frame/GOP output,
caption pauses and source wording, invalid receipt rejection, pacing limits,
existing model transports, workspace/queue behavior and production JavaScript
request/state contracts. JavaScript checks use controlled DOM/network
doubles; they do not replace rendered-browser testing.

Reproduce the main checks with:

~~~bash
python -m unittest discover -v
python scripts/verify_visual_sync.py --output ./visual-sync-check
~~~

For the baseline comparison, additionally supply the compatible earlier
MP4s using `--baseline-natural` and `--baseline-exact`. Without those options,
the script does not claim baseline audio equivalence. The retained duration,
pacing, provider-fixture and PostgreSQL rehearsal scripts remain separately
documented in the README; historical receipts keep their release-specific
scope. The validation directory identifies the archived v2.4 evidence
separately.

## Duration, compatibility and upgrade

One complete script remains limited to **1–240 selected seconds**, up to
12,000 characters and 40 scenes of at most 300 characters. Exact mode fills
the selected target when the complete narration fits. Natural mode uses it
as a maximum, preserving measured voice, 0.55-second scene tails and any
longer manual minimums. The renderer never cuts words or automatically
speeds them up to force a fit.

The **two-second GOP** is an encoding/seek interval inside the video. It does
not reduce the four-minute video limit, and a 240-second video does not use
240-second keyframe spacing. Extra scene-boundary keyframes are allowed.

v2.5 keeps the v2.4 **39-table schema**. New presentation fields live inside
project/job JSON. Stop old API and worker processes before upgrading, back
up state and keys, and start a consistent source version across the
deployment. Existing completed media is not silently rerendered. Use Edit
copy and a new idempotency key to request the new presentation or pacing.

Older storyboard responses without `visual_kind`/`headline` remain accepted.
Optional fields are stored only when supplied, preserving earlier canonical
request shapes. The internal scene manifest now identifies itself as
`ai-reels-studio.scene-manifest.v2.5`; native HyperFrames execution remains
pending.

Model connections, the outbound GPU bridge, account/team controls, billing
adapters and publishing foundations remain available under their existing
setup and authorization requirements. A text-model connection does not
create an image/video, TTS or forced-alignment adapter.

## Remaining limits and evidence boundaries

- The ten subjects are procedural illustrations. They do not cover arbitrary
  narrated objects/actions, retrieve licensed B-roll or create photorealistic
  footage. Automatic keyword suggestions and model-authored choices still
  require editorial judgment.
- Offline phrase timing is approximate. Whisper supplies transcription
  timestamps, not forced alignment of the original script. English/Bengali
  word accuracy has not been measured against a manual timing reference.
- The waveform shows normalized measured amplitude. It does not establish
  pronunciation, voice naturalness, intelligibility or a loudness target.
  Audio signal/byte checks are not a human listening review.
- Responsive editor rules and safe DOM controls are implemented. Actual
  mobile/desktop rendered-browser layout and interaction QA remains pending;
  the observed visual review was of rendered video frames.
- This release's acceptance run used local offline speech and controlled
  test infrastructure. Real external model/voice providers, GPU inference,
  live social publication, hosted TLS, payments, SMTP delivery and cloud
  storage operations were not rerun as part of this media validation.
- Existing publishing eligibility, permissions and API setup requirements
  remain. Live publication stays off by default, and render creation does not
  publish a social post.

The next concrete work items—real alignment evaluation, user/stock media
handling, separate image/video providers and broader editorial controls—are
listed in the Bangla TODO without being marked as shipped capabilities.
