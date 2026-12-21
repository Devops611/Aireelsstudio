# AI Reels Studio v2.6.0 — Style Library & Production Review

Release date: **17 December 2026 · Asia/Dhaka**  
Status: **Runnable private-pilot build with tested local rendering.**

## Result

The Creator now has a searchable 630-recipe Style Library, per-scene reference
choices, explicit palette application and a production review panel. The editor
also distinguishes the selected completed video from current unsaved edits and
provides measured scene navigation for the actual MP4.

The new workflow builds on the existing complete-script, four-minute renderer.
It preserves narration, scene timing, captions and authored visual subjects.
A recipe can guide a scene and color an existing illustration. Native recipe
geometry, materials, lighting and movement remain reference directions.

Start and cumulative setup: [README.md](README.md). Bengali workflow/checklist:
[docs/STUDIO_V26_TODO_BN.md](docs/STUDIO_V26_TODO_BN.md). Field contracts and exact
precedence: [docs/API_V26.md](docs/API_V26.md). Earlier visual/sync release:
[docs/RELEASE_V25.md](docs/RELEASE_V25.md).

## Implemented

| Area | Resulting behavior |
| --- | --- |
| Catalog | 630 recipes in 15 families, bounded literal search, a small Bengali search vocabulary, pagination and direct numeric lookup. |
| Source detail | Real palette swatches, source subject, construction/surface/light/movement directions and immutable upstream links. |
| Scene selection | New choices default to Reference only. Apply palette colors is explicit. Selection does not replace narration, subject or headline. |
| Scene palette | First swatch supplies the background; the most contrasting other swatch supplies the accent. Black/white fallback is recorded when needed. Each scene starts from its own project base palette. |
| Preparation/queue | Validated ID and mode survive prepare, quote, immutable job, rendering and export. Changed settings invalidate old quotes/idempotency specifications. |
| Receipt | Selected recipes require canonical style provenance/colors in visual_sync before assets are promoted or credits captured. Forged or incomplete claims are rejected. |
| Studio workflow | Script → Direction → Look → Sound → Review navigation and a compact scene map that opens the corresponding editor card. |
| Production checks | Current preparation, timing estimate, automatic/abstract visual choices, narration/all-audio mute, caption precision and recipe scope appear together. No quality score or extra approval checkbox. |
| Preview binding | An older video remains available after edits with a clear version notice. Editor links seek only when all media inputs match, rather than matching scene count alone. |
| Rendered chapters | Separate buttons navigate the selected completed MP4 from measured scene frame positions. |
| Editing protection | Recipe choices survive scene reorder/Edit copy. A full-script rebuild that would drop recipes is explicitly labeled; silent automatic rebuilding is blocked. |

## Source boundary

The recipe data is pinned to
`839fc738a85513fc7bd14fb36076029e3d6ac89f` in
[petergpt/cpp-3d-styles](https://github.com/petergpt/cpp-3d-styles).
All 630 JSON files are unmodified and checked against their complete byte digest.
The original MIT notice and approved reference-skill provenance are retained.
The application includes no upstream C++ source, build/extraction scripts,
binaries or pre-rendered style films. Its catalog runtime performs local reads.

Choosing **Grey clay render** therefore records a creative direction; in Palette
mode it uses that recipe's colors on the current illustration. It does not
create a clay model. The UI and completed report state this distinction.

## Actual local media acceptance

`scripts/verify_style_library.py` exercised real local authentication, project
preparation/quote, idempotent queue submission, worker rendering, download and
credit capture. It finished in **34.087 seconds** in this
environment; this is a single rehearsal time, not a speed benchmark.

| Output | Policy | Actual media |
| --- | --- | --- |
| Style-Control | Natural narration, maximum 30 seconds | 16.7 seconds / 501 frames |
| Style-Library-Demo | Same script and voice settings, two explicit palettes and one reference | 16.7 seconds / 501 frames |

Both outputs are **1080×1920, 30fps H.264, AAC 48kHz stereo**, with a measured
maximum GOP gap of **2 seconds**. Complete original narration and SRT wording
were preserved. Narration occupies 14.4145 seconds; required scene tails and
frame rounding add 2.2855 seconds. Offline/native captions are plain/estimated.

| Scene | Subject | Recipe mode | Evidence compared with control |
| --- | --- | --- | --- |
| 1 | Idea / bulb | 503 Wet streets at night · Palette | Actual sample pixels change; background matches the selected palette within codec tolerance. No street footage is generated. |
| 2 | Model / processor | 603 Grey clay render · Palette | Actual sample pixels change; grey recipe colors apply to the same processor illustration. |
| 3 | Voice / waveform | 537 Soft 3D app icon · Reference only | Sampled decoded pixels are identical to the control; project colors remain. |
| 4 | Publishing / calendar | No recipe | Sampled decoded pixels are identical to the control; previous palette does not leak. |

**Decoded AAC audio is byte-for-byte identical across the two videos**, and
all measured scene timings are identical. Artwork is present at checked scene
starts and final narration-occupied frames. Eight sandbox credits were captured
once, with zero remaining reservations. No paid provider call or social post ran.

Frames inspected at **2, 6, 10 and 14 seconds** showed the intended bulb, processor,
microphone/waveform and calendar, with headline and caption areas separate.
This is a sampled comparison against four explicitly authored subjects. It does
not prove arbitrary semantic matching, exact word alignment or voice naturalness.
No listening assessment is claimed.

Detailed evidence: [validation/style-library-validation.json](validation/style-library-validation.json)
and [validation/visual-review.json](validation/visual-review.json). The `demo/`
folder contains both actual MP4s and their SRT, project and manifest files.

## Final regression

**582 tests passed; zero failures, errors or skips**, in the final
**114.730-second** run. All **789 source,
web, test and catalog files** remained unchanged throughout that run.

Source snapshot SHA-256:
`04f43aa51631225794319ee597a8ccab3ecec77e5c086f3207fa75c40b01434e`

The suite covers all 630 recipes and byte integrity; strict selection/search
boundaries; auth/workspace/viewer behavior; canonical receipts before capture;
idempotency and old fingerprints; actual render frames/audio; existing timing,
model, account, publishing and queue contracts; and actual JavaScript scripts
with controlled DOM/network responses. New UI suites also cover stale responses,
recipe preservation, mute warnings and wrong-version preview seeking.

Authoritative result: [validation/unit-tests.json](validation/unit-tests.json).
The source inventory is [validation/source-sha256.json](validation/source-sha256.json).
Documentation and package inventory are separate from that code snapshot.

```bash
python -m unittest discover -v
python scripts/verify_style_library.py --output ./style-library-check
```

## Browser and operational limits

The connected browser setup timed out. The cloud browser could not reach the
executor-local preview server; it returned connection refused, and its error
page could not be inspected under URL policy. No workaround was attempted.
**Actual desktop/mobile rendered-browser QA remains pending.** The UI tests
establish script/request behavior, not screenshot-level layout correctness.
See [validation/browser-review.json](validation/browser-review.json).

This is a private-pilot release. Live text/image/video providers, rented GPUs,
Bengali pronunciation, manual forced-alignment accuracy, licensed B-roll,
commercial deployment, real payments and live social uploads were not verified
as part of this update. The existing ten procedural illustrations are a bounded
visual vocabulary. Source recipe directions do not broaden that vocabulary by
themselves. Native HyperFrames execution remains pending.

## Upgrade and retained capacity

One complete script still supports a selected **1–240 seconds**, 12,000
characters and up to 40 scenes of 300 characters each. Natural mode treats the
target as a cap; Exact mode fills the target when complete narration fits.
The two-second keyframe interval is independent of total video duration.
The new demos are 16.7 seconds; historical four-minute media evidence is retained
in its original validation folders and was not rerun as new media evidence.

v2.6 retains the **39-table schema**. New selection/report fields live in JSON.
Stop old gateway/workers, back up state/media/keys and deploy a consistent source
version. Unselected legacy requests preserve their fingerprints; old worker
results may complete only jobs without recipes when their style report is absent.
Existing ready media is unchanged. Use Edit copy and a fresh render specification
for new direction or palette choices.

The internal scene manifest is `ai-reels-studio.scene-manifest.v2.6`.
`visual_sync` retains its v1 schema with optional selected-style fields.
Model connections/GPU bridge, auth/team roles and publishing setup remain under
their existing contracts; adding a text model does not create an image/video/TTS
adapter. Render creation does not publish to a social account.
