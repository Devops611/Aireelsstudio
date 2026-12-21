# v2.3 API — Narration pacing and fit

These are additive changes to [the v2.2 API](API_V22.md). Existing session,
exact-origin, workspace, role, credit and idempotency requirements still apply.
Use the selected workspace header for scoped browser/API requests.

## Choose a pacing mode

| Request fields | Resulting timing |
| --- | --- |
| `target_seconds: 137`, mode omitted or `"exact"` | Exactly 4,110 frames at 30 fps, provided all narration and scene minima fit. |
| `target_seconds: 137`, `pacing_mode: "natural"` | Complete measured narration, scene tails and minima, with at least 30 frames and at most 4,110 frames. |
| Target omitted or `null`, mode omitted or `"exact"` | Retained legacy automatic timing, capped at 7,200 frames. |
| Target omitted or `null`, `pacing_mode: "natural"` | Rejected: natural pacing requires a selected maximum. |

Targets must be JSON integers from 1 to 240. Strings, booleans, fractional
numbers and nonfinite values are rejected. `pacing_mode` accepts only `exact`
and `natural`; an explicit `null` is invalid. Missing mode defaults to exact.

`GET /api/video/capabilities` adds:

```json
{
  "pacing_modes": ["exact", "natural"],
  "default_pacing_mode": "exact"
}
```

The retained capability fields describe the one-to-240-second target range,
30 fps, 12,000 script characters, 40 scenes and 300 characters per scene.

## Prepare a complete script

`POST /api/script/prepare` example:

```json
{
  "script": "Choose one useful idea. Explain it clearly. End with an action the viewer can take.",
  "target_seconds": 60,
  "pacing_mode": "natural",
  "speed": 0,
  "language": "en"
}
```

Preparation retains `target_seconds`, `scenes`,
`estimated_speech_seconds` and `warnings`. It adds `pacing_mode` and a
`fit_report` object:

| Field | Meaning |
| --- | --- |
| `basis` | Always `"heuristic"`; no speech provider is called. |
| `pacing_mode`, `target_seconds` | The policy and selected exact length or upper bound. |
| `estimated_speech_seconds` | Text/speed estimate across all scenes. |
| `estimated_required_seconds` | Frame-rounded sum of the larger narration-plus-tail or manual minimum for each scene, including the natural-mode output floor. |
| `estimated_output_seconds` | Target in exact mode, estimated required output in natural/legacy mode, or `null` on likely overflow. |
| `estimated_added_hold_seconds` | Projected output minus narration estimate; `null` on likely overflow. |
| `suggested_target_seconds` | At least one, rounded up from required time, or `null` if it exceeds 240 seconds. It is not a measured-fit guarantee. |
| `status` | `likely_overflow`, `substantial_holds`, or `within_estimate`. |
| `scenes` | One-based scene index, estimated narration, manual minimum, required duration, projected output and projected added hold. |

`substantial_holds` means added hold exceeds one quarter of projected output.
All estimates remain advisory. Narration that appears to fit can still be too
long after actual synthesis, and the reverse is possible. The actual worker
measurement decides whether a video is accepted. A preparation warning does not
rewrite the script, change speaking speed, reserve credits or enqueue a job.

Pass an edited narration-bearing `storyboard` with the updated complete script
to refresh the report after changing scene order or minimums. The same complete
text, in the same order, must remain in the script and storyboard. Each scene's
`duration` is a minimum, not a request to cut narration to that length.

## Quote and render

Use the prepared narration and scene settings with
`POST /api/projects/quote` and `POST /api/projects`. Include the selected
`pacing_mode` and `target_seconds` in both requests. The quote remains one credit
per scene plus one additional credit per procedural 3D scene, captured only on
successful completion. Natural mode uses the same scene-based pricing.

Send a unique `Idempotency-Key` for a new render. Repeating that key with the
same canonical specification returns the existing job. Changing pacing mode,
target, narration or settings with the same key is rejected. Pre-v2.3 requests
without a mode normalize to exact for compatible replays.

All narration is synthesized before any visual encoding. The engine measures
48 kHz PCM samples and preserves every sample. Exact mode retains a 0.1-second
tail per scene and distributes surplus target frames. Natural mode uses a
0.55-second tail per scene and does not allocate surplus target frames. Legacy
automatic mode retains its 0.55-second tails and previous output rules.

If measured speech and manual scene minima cannot fit, the job fails before
visual rendering and releases its reservation. Edit a copy to change the
request. An explicit retry reuses the original immutable settings.

## Read measured completion

The completed project and its exported scene manifest expose the selected
pacing and measured timing. The public project adds:

| Field | Meaning |
| --- | --- |
| `pacing_mode` | `exact` or `natural`. |
| `timing_mode` | Retained `target`/`auto`, or new `natural`. |
| `narration_seconds` | Total duration of the actual synthesized narration clips, including pauses already inside them. |
| `added_hold_seconds` | Additional silence appended to fill scene slots after the narration clips. |
| `unused_target_seconds` | Selected target minus actual output, or `null` for legacy automatic timing. |
| `scene_timing` | One object per scene, containing `scene`, `frames`, `duration`, `narration_seconds` and `added_hold_seconds`. |

The existing `duration`, `actual_frames`, `actual_durations`, `fps` and
`container_duration` fields remain. Narration plus added hold equals output
duration within reported decimal precision. Each scene duration equals its
frame count divided by 30. Completion checks frame count, audio/video/container
duration and the selected mode's bound before making the output ready.

The manifest uses the internal AI Reels Studio v2.3 schema. It is an export
boundary for a future native HyperFrames runner, not an assertion that an
official HyperFrames execution service was invoked.

## Director, batch, strategy and campaign

These planning endpoints accept `pacing_mode` and the existing duration field.
Director also validates the selected speaking speed and uses it in its budget.
The generated plan returns the same heuristic report shape. Batch, strategy and
campaign/Agent production preserve pacing when submitting their render jobs.

Batch planning and queueing happen in one request. Its form can explain mode
behavior before submission but cannot truthfully display measured or individual
fit results before those scripts exist. Completed jobs show their actual timing.

## Upgrade and practical limits

No database table or column is added. Old queued jobs without a pacing field
continue with their existing exact or automatic behavior. Historical completed
jobs remain readable without newly introduced measurements; clients should
display unavailable values as unavailable rather than guessing.

The maximum remains four minutes for one script. Natural pacing does not remove
silence inside a synthesized voice clip or shorten manual scene minimums. Voice
provider, language and alignment support are unchanged. In particular, the
bundled verification uses offline English narration; real Bengali narration
needs eSpeak/eSpeak NG or a configured compatible voice provider.
