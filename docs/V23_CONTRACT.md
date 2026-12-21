# v2.3 — Narration Pacing & Fit contract

## Request and compatibility

`pacing_mode` is `exact` (default) or `natural`. Natural requires an explicit
integer `target_seconds` from 1 to 240. The target is exact in exact mode and an
upper limit in natural mode. Missing/null targets with default exact mode retain
legacy automatic timing. No SQL migration is required.

Natural mode uses measured complete narration, a 0.55-second tail per scene,
frame rounding, and manual scene minimums. It does not allocate surplus target
frames. Its total output has a one-second floor. Exact mode retains the
0.1-second tail, proportional surplus allocation, and exact target frames.
Legacy automatic timing retains its existing 0.55-second tail and output rules.
All modes retain the global 240-second maximum. No narration samples are cut;
voice speed and user scene minimums are never changed implicitly.

## Preparation report

`POST /api/script/prepare` retains existing fields and adds `pacing_mode` and
`fit_report`. The report is derived locally, without a TTS request or new queue:

```json
{
  "basis": "heuristic",
  "pacing_mode": "exact",
  "target_seconds": 60,
  "estimated_speech_seconds": 20.0,
  "estimated_required_seconds": 20.1,
  "estimated_output_seconds": 60.0,
  "estimated_added_hold_seconds": 40.0,
  "suggested_target_seconds": 21,
  "status": "substantial_holds",
  "scenes": [
    {
      "scene": 1,
      "estimated_speech_seconds": 20.0,
      "minimum_seconds": 0,
      "estimated_required_seconds": 20.1,
      "estimated_output_seconds": 60.0,
      "estimated_added_hold_seconds": 40.0
    }
  ]
}
```

The numbers above illustrate fields, not a fixture. Sum the larger requirement
of estimated speech plus mode-specific tail or the minimum for EACH scene.
Report estimated overflow without suggesting that a clamped 240-second value
would be sufficient. On overflow, projected output/hold values are null because
that request is not currently expected to produce an accepted video. Suggested
target is the ceiling of required seconds, at least one, or null above 240.
Status is `likely_overflow`, `substantial_holds` (added hold > 25% of projected
output), or `within_estimate`. No heuristic report claims measured fit.

Director validates and uses speaking speed in its budget and returns the same
report shape for its generated scenes. Automation preserves pacing selection.

## Completed report

Existing timing fields remain, including `narration_seconds` (the duration of
the synthesized narration clips, including pauses already inside those clips).
New fields are `pacing_mode`, `added_hold_seconds`, `unused_target_seconds`, and
`scene_timing`:

```json
{
  "pacing_mode": "natural",
  "timing_mode": "natural",
  "added_hold_seconds": 0.55,
  "unused_target_seconds": 40,
  "scene_timing": [
    {"scene": 1, "frames": 600, "duration": 20.0,
     "narration_seconds": 19.45, "added_hold_seconds": 0.55}
  ]
}
```

Each scene's narration audio plus added hold equals its frame duration. Totals
must match all scenes. Unused target is null for legacy automatic jobs and
otherwise target minus output. `timing_mode` retains `target` and `auto` and adds
`natural`. Queue completion independently rejects mismatched target/mode,
invalid receipts, wrong frame counts, or over-budget media before accepting it.

Pacing mode is part of immutable specifications and idempotency; output-only
measurements are excluded from request fingerprints. Missing modes in old jobs
normalize to exact for compatible replays.

## Interface

Creator, dashboard, and batch offer Exact length / Natural narration. The numeric
control reads Exact video length / Maximum video length respectively. Display
the heuristic fit report near Queue and measured totals only on completed jobs.
All configuration edits invalidate stale reports/quotes. Old project copies
reset pacing to exact; new copies preserve their pacing mode. Batch cards offer
Edit copy for narration-fit recovery. Do not invent per-item batch estimates.

## Verification

Check exact and natural rendering of identical scripts, full narration/caption
preservation, manual minima, one-second floor, the selected upper bound,
239/240/241, legacy idempotency, changed-mode collisions, report arithmetic,
stale frontend state, and end-to-end HTTP propagation. A real four-minute exact
render and its shorter natural counterpart provide current media evidence.
