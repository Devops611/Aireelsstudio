# v2.5 API — Visual Direction & Narration Sync

This release adds reviewable scene subjects, short headlines and a completed
visual/caption timing report. It uses the existing preparation, quote and
render endpoints. Session authentication, exact-origin checks, workspace
selection, roles, credit accounting and idempotency rules remain in force.
Send the selected workspace's `X-Workspace-ID` for scoped API operations.

The rendering capability is a bounded set of local procedural illustrations.
It is not arbitrary image/video generation, footage retrieval or automatic
semantic approval. Text-model connections continue to generate text and
storyboard metadata under the [v2.4 model contract](API_V24.md).

## 1. Defaults and retained duration contract

Fresh Creator and dashboard projects now choose **Natural narration**. The
browser explicitly sends `pacing_mode: "natural"` with a selected maximum.
Existing projects retain their saved mode. **An API request that omits
`pacing_mode` still normalizes to `exact`.** The capability default is a UI
starting value, not a change to omitted-field request semantics.

`GET /api/video/capabilities` returns:

```json
{
  "max_duration_seconds": 240,
  "min_duration_seconds": 1,
  "max_script_characters": 12000,
  "max_scenes": 40,
  "max_scene_characters": 300,
  "fps": 30,
  "default_duration_seconds": 30,
  "pacing_modes": ["exact", "natural"],
  "default_pacing_mode": "natural"
}
```

| Request | Timing behavior |
| --- | --- |
| Integer `target_seconds` from 1–240; mode omitted or `exact` | Exactly `target_seconds × 30` frames if all narration and scene minimums fit. |
| Integer target; mode `natural` | Complete measured narration, 0.55-second scene tails and any longer manual minimums; at least 30 frames, no more than the selected maximum. |
| Target omitted or `null`; mode omitted or `exact` | Legacy automatic timing, still capped at 240 seconds. |
| Target omitted or `null`; mode `natural` | Rejected: natural pacing requires an explicit maximum. |

Booleans, strings and fractional target values are rejected. A scene's
`duration` remains a minimum, not permission to cut its narration. All scene
minimums together must fit the selected limit. The engine measures every
complete voice clip before expensive visual rendering and rejects a measured
overflow; it does not automatically remove words or speed up speech. Failure
releases the reserved render credits.

See [API_V23.md](API_V23.md) for the retained fit-report and measured pacing
fields, and [API_V22.md](API_V22.md) for complete-script splitting. The older
v2.3 capability example describes that release's UI default; v2.5 uses the
capability response above.

## 2. Per-scene visual metadata

Two optional fields are added to each `storyboard` scene:

| Field | Accepted value and meaning |
| --- | --- |
| `visual_kind` | `auto`, `idea`, `workflow`, `model`, `voice`, `video`, `publishing`, `analytics`, `education`, `nature`, or `typography`. Omission means automatic resolution. `null` and unknown values are rejected. |
| `headline` | A string of at most 72 characters, with no control/surrogate characters. Leading/trailing whitespace is trimmed. Empty or absent text requests a short excerpt from the narration. |

The narration is the complete spoken text. A headline is presentation text;
shortening a headline never changes the narration. Automatic headlines are
bounded excerpts, not a separate generative summarization call. The full
source wording remains in the narration and downloadable captions.

| Illustration kind | Local visual treatment |
| --- | --- |
| `idea` | Light bulb and filament. |
| `workflow` | Connected input, adjustment and completion cards. |
| `model` | Model chip, connected nodes and input/output cards. |
| `voice` | Microphone and a waveform driven by measured narration amplitude. |
| `video` | Video/storyboard frames and a simple editing strip. |
| `publishing` | Calendar and send symbol, without a claimed real date or posted status. |
| `analytics` | Illustrative unlabeled bars, not actual account measurements. |
| `education` | Open book. |
| `nature` | Leaf and veins. |
| `typography` | Neutral quotation form for text or unsupported subjects. |

### Resolution order

1. A non-`auto` `visual_kind` is used as the explicit storyboard choice.
2. Otherwise, a retained `visual: "cube3d"` or `"torus3d"` uses the legacy
   abstract 3D renderer.
3. Otherwise, a limited English/Bengali keyword vocabulary suggests one of
   the supported semantic illustrations. English terms use word boundaries;
   specific model/voice terms take priority over generic video terms.
4. An unsupported subject receives neutral `typography` and a review flag.

Automatic selection is heuristic. It does not understand arbitrary actions,
context, negation or every Bengali inflection. Its output is a suggestion to
review, not a calibrated relevance score.

The legacy `visual` enum remains `orbit`, `grid`, `pulse`, `cube3d`, `torus3d`.
It is retained for compatibility; do not put the semantic kinds in that field.
With v2.5's illustration renderer, the old orbit/grid/pulse values do not force the
old repeated grid-and-dot layout. To override a legacy cube with a model
illustration, send `visual_kind: "model"`; to retain the cube, leave the kind
absent or `auto`.

The existing `transition` values remain `fade`, `slide` and `zoom`. In the new
illustrations they affect secondary accents. The essential subject and
headline are visible from the scene's first frame through its final frame;
they are not delayed by a full-frame entrance or hidden by a fade-out. A
reference style influences the background/foreground palette. It no longer
overrides the selected subject or scene transition.

## 3. Prepare, review, quote and render

`POST /api/script/prepare` accepts the new fields through the existing
narration-bearing storyboard. For example:

```json
{
  "title": "One useful idea",
  "script": "Start with one clear idea.",
  "target_seconds": 15,
  "pacing_mode": "natural",
  "language": "en",
  "voice_provider": "offline",
  "alignment": "native",
  "caption_mode": "karaoke",
  "storyboard": [
    {
      "narration": "Start with one clear idea.",
      "duration": 0,
      "transition": "fade",
      "visual": "orbit",
      "visual_kind": "idea",
      "headline": "One clear idea"
    }
  ]
}
```

Every narration-bearing storyboard must preserve the complete `script` text
in order, allowing whitespace changes only. Alternatively, prepare a plain
script first, then edit the returned scenes and resubmit the matching full
script. Metadata-only legacy boards keep their short line-based mapping;
they cannot silently move choices to different narration after splitting.

Preparation retains `fit_report`, estimated speech time and warnings. Each
prepared scene now also includes `visual_review`. The scene in the example
above includes:

```json
{
  "narration": "Start with one clear idea.",
  "duration": 0.0,
  "transition": "fade",
  "visual": "orbit",
  "visual_kind": "idea",
  "headline": "One clear idea",
  "visual_review": {
    "kind": "idea",
    "headline": "One clear idea",
    "source": "storyboard",
    "matched_terms": [],
    "needs_review": false
  }
}
```

| Review field | Meaning |
| --- | --- |
| `kind` | Resolved illustration; may also be `cube3d` or `torus3d` for a legacy scene. |
| `headline` | The actual short headline selected or extracted. |
| `source` | `storyboard`, `keyword`, `fallback`, or `legacy3d`. |
| `matched_terms` | Recognized terms supporting a keyword suggestion; empty for explicit, fallback and legacy 3D selections. It is not a semantic explanation. |
| `needs_review` | Always `true` for keyword, fallback and legacy 3D choices. `false` for an explicit non-auto storyboard kind means it was explicitly selected; it does not certify a human review or the correctness of an AI-authored choice. |

Preparation is local validation and estimation. It does not synthesize a
voice, retrieve imagery, call an image model, reserve credits or start a
render. Its offline/native warning explains that karaoke requests will use
plain captions when word-level timestamps are unavailable.

Use the same selected settings with `POST /api/projects/quote`, then
`POST /api/projects`. The `/api/quote` alias remains available. The quote is
server-side; editing scene direction, text or timing requires a fresh quote.
In the UI, these edits also invalidate the previous preparation guidance.

Send a unique `Idempotency-Key` for a new immutable render specification.
Repeating the key with the same canonical specification returns the existing
job. Changed narration, subject, headline, timing or other render settings
with that key are rejected. New optional fields are preserved only when
supplied, so older requests do not acquire new default keys in their saved
fingerprints. Adding an explicit optional field is still a specification
change; do not assume omitted and explicitly supplied `auto` are identical
for idempotency.

### Credit rule and legacy 3D

Standard illustration scenes cost one credit each. The existing additional
credit applies only to a scene whose `visual` is `cube3d`/`torus3d` **and** whose
`visual_kind` is absent or `auto`. An explicit semantic kind overrides the 3D
geometry and is priced as a standard scene. The quote, queue reservation and
renderer use this same precedence. Credits are captured only after accepted
success; failure/cancellation releases the reservation.

The Director can request and retain optional `visual_kind` and `headline`
fields from a selected text-model connection. Older model responses without
them remain accepted if their existing narration/transition/visual fields
are valid. Invalid supplied kinds or headlines fail the request without an
automatic inference retry. Batch generation preserves scene choices rather
than cycling them into arbitrary 3D variants.

## 4. Caption timing and original words

The request fields `voice_provider`, `alignment` and `caption_mode` are
unchanged. Requested caption mode and effective rendered mode can differ.

| Timing source reported | Precision and behavior |
| --- | --- |
| `estimated_duration` | `estimated`; original words receive duration-based estimates. A karaoke request becomes plain phrase captions, with a warning. This is the offline/native path. |
| `edge_word_boundary` | `word`; validated native provider timestamps can drive word highlighting. Availability still depends on the optional provider and runtime. |
| `whisper_transcription` | `word` only when validated recognized words match the original script. It is transcription, not forced alignment or independently verified word onset accuracy. |
| `provided_timestamps` | `word`; compatibility path for internal callers/tests supplying cue lists. This release adds no public endpoint for uploading arbitrary timing lists. |

Timestamp validation checks finite, nonnegative, ordered, nonoverlapping
intervals inside the measured voice duration. A missing/invalid interval or
recognized-word mismatch produces estimated timings for the complete
original script, with warnings. Recognition never replaces the caption text
with a different transcript. Accepted source timings keep the original case
and punctuation.

Karaoke uses absolute highlight intervals. For example, words timed at
0.0–0.2 seconds and 0.8–1.0 seconds retain the intervening pause; the second
word does not start highlighting at 0.2 seconds. ASS timestamps are rounded
once to centiseconds rather than accumulated as rounded word durations.
This fixes interval handling; it does not independently prove that the
provider or recognizer placed every boundary correctly.

`caption_mode: "plain"` displays bounded phrases. `"off"` disables burned-in
caption events but still exports all original words in `captions.srt` and
the report's phrase schedule. SRT uses phrases, not an assertion of exact
word-level alignment. Long phrases are wrapped/scaled within the caption
area; source words are not silently discarded to make them fit.

Whisper remains an optional local transcription dependency and may need its
model assets downloaded before use. A workspace GPU text-model connection
does not provide Whisper, TTS or a new speech-alignment service.

## 5. One timeline and the completed report

The engine measures narration as 48 kHz PCM and allocates 30fps video frames:
each frame spans 1,600 PCM samples. Scene start frames determine narration
placement, caption offsets and illustration timing. Voice waveform amplitudes
are per-frame PCM RMS measurements, normalized within the scene; padding
after narration contributes zeros. The waveform is an amplitude display,
not a speech recognition or loudness-calibration result.

The completed project exposes a server-generated `visual_sync` object through
the existing project APIs and `project.json`. The scene manifest includes the
same validated report. It is generated after rendering and is separate from
the pre-render `visual_review` suggestion.

| `visual_sync` field | Meaning |
| --- | --- |
| `schema` | `ai-reels-studio.visual-sync.v1`. |
| `fps` | `30`. |
| `scene_count` | Number of narration scenes. |
| `hold_ratio` | Measured added-hold seconds divided by accepted video duration, rounded to six decimal places. |
| `warnings` | Caption provenance/fallback notes, automatic/abstract visual review notes and an added-hold warning above 25%. |
| `scenes` | Ordered records below; one per narration scene. |

| Per-scene record | Meaning |
| --- | --- |
| `scene` | One-based scene number. |
| `start_frame`, `end_frame` | Contiguous frame interval; start inclusive, end exclusive. |
| `narration_start_frame` | Same as the scene start. |
| `narration_end_frame` | End of the last frame occupied by measured narration, rounded up to a frame boundary. |
| `kind`, `headline`, `source`, `needs_review` | Actual resolved presentation choice and its provenance. `matched_terms` is a preparation field and is not copied into this report. |
| `caption_mode` | Effective `plain`, `karaoke` or `off`, not merely the requested mode. |
| `timing_source`, `timing_precision` | Timestamp provenance and `word` or `estimated` precision. |
| `caption_segments` | Ordered phrase objects with video-relative `start`, `end` in seconds and original `text`; retained even when captions are off. |

Queue completion validates the report against scene order, frame totals,
measured narration, selected subject/headline and original caption wording.
A malformed or mismatched report is not accepted as a successful completed
render. Old completed projects without this report remain readable; no
verified report is fabricated for them.

The report is an inspectable consistency receipt. It is **not** proof that an
illustration depicts every narrated action, that an automatic choice was
approved, or that word alignment/voice quality has passed a human assessment.
The Creator displays these fields so the user can review the actual result.

## 6. Outputs, upgrades and evidence

Existing authenticated output paths remain:

- `/projects/{project_id}/video.mp4`
- `/projects/{project_id}/captions.srt`
- `/projects/{project_id}/scene-manifest.json`
- `/projects/{project_id}/project.json`

The internal manifest schema is
`ai-reels-studio.scene-manifest.v2.5`. It retains measured timing and frame
positions, carries authored visual metadata and includes `visual_sync` when
available. Its integration status explicitly remains **internal interchange;
native HyperFrames execution pending**.

v2.5 adds JSON metadata, not SQL tables. The v2.4 39-table schema, model
connections and worker bridge remain in place. Stop old API/render processes
before upgrading so an older worker cannot process a new presentation
specification. Existing media is not automatically rerendered. Use Edit copy
and a new idempotency key to request updated visuals or pacing.

Run the scoped local acceptance rehearsal with:

```bash
python scripts/verify_visual_sync.py --output ./visual-sync-check
```

It starts a local authenticated gateway/worker fixture and creates three real
videos: the same short script in Natural and Exact modes, plus an explicitly
directed four-scene storyboard. It checks actual codec/dimensions/frame
counts, subtitle wording, completed reports, nonzero decoded audio, boundary
artwork contrast and sandbox credit settlement. It writes MP4, SRT,
project/manifest files and `visual-sync-validation.json` into the selected
output directory.

Optional `--baseline-natural /path/to/old-natural.mp4` and
`--baseline-exact /path/to/old-exact.mp4` compare decoded audio against a
compatible baseline. They are explicit inputs; no baseline equivalence is
claimed when those options are omitted.

The script does not call a real text provider, use a GPU, publish socially,
fetch B-roll, automatically verify semantic relevance, measure word timings
against a manual ground truth or conduct human listening. Boundary contrast
is an engineering visibility check, not an editorial quality score. Current
run results and test totals are recorded separately in [RELEASE.md](../RELEASE.md)
and the packaged validation receipts. The previous release is preserved in
[RELEASE_V24.md](RELEASE_V24.md).
