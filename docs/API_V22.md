# API v2.2: custom video duration

All existing account, workspace, queue and publishing APIs remain available.
The canonical project duration field is `target_seconds`. It accepts integer
values from **1 through 240**. Strings, booleans, fractional values and values
outside that range are rejected. Omitted or `null` values retain legacy automatic
timing, which is also capped at 240 seconds.

Use an authenticated session. Include the selected `X-Workspace-ID` on team
mutations and the configured `Origin` on every POST. Preparing scripts, planning
with Director and submitting renders require `content.write` permission.

## Discover capacity

`GET /api/video/capabilities` returns the server's limits:

```json
{
  "min_duration_seconds": 1,
  "max_duration_seconds": 240,
  "default_duration_seconds": 30,
  "max_script_characters": 12000,
  "max_scenes": 40,
  "max_scene_characters": 300,
  "fps": 30
}
```

One second is a supported target, provided its actual narration and any scene
minimum can fit. The duration setting is not a guarantee that an arbitrary
script will fit that amount of time.

## Prepare a complete script

`POST /api/script/prepare` is local preparation; it does not synthesize speech,
reserve credits, create a job or publish anything.

```json
{
  "script": "Choose the length your story needs. Write one complete script, prepare the scenes, and render a video that keeps every spoken word.",
  "target_seconds": 17
}
```

The result includes `target_seconds`, `scenes`, `estimated_speech_seconds` and
`warnings`. Each scene has `narration`, `duration`, `visual` and `transition`.
Whitespace can be normalized when splitting, but narration content is retained.
The estimate is heuristic; actual voice duration is measured by the renderer.
Input that would need more than 40 scenes or contains an unsplittable token over
300 characters is rejected rather than truncated.

## Quote and submit

Use `POST /api/projects/quote` or the compatible `POST /api/quote`, then submit
the same configuration to `POST /api/projects`. When using prepared scene
objects, join their narration with newlines for the top-level script so the
storyboard has an exact scene mapping.

```json
{
  "title": "A custom seventeen-second story",
  "script": "Choose the length your story needs.\nKeep every spoken word.",
  "target_seconds": 17,
  "style": "cinematic",
  "language": "en",
  "voice_provider": "offline",
  "caption_mode": "karaoke",
  "music": true,
  "sfx": true,
  "storyboard": [
    {"narration": "Choose the length your story needs.", "duration": 5, "visual": "orbit", "transition": "fade"},
    {"narration": "Keep every spoken word.", "duration": 4, "visual": "grid", "transition": "slide"}
  ]
}
```

Scene `duration` is a **minimum**, not a separate clip-length override. Its range
is 0–240 seconds; combined minimums must be no greater than the selected target
or, for automatic timing, the hard 240-second cap. Frame rounding and narration
can still make the measured minimum exceed a target. The worker reports that
failure without accepting a shortened video.

The quote uses all normalized scenes. Cost remains one credit per scene plus
one additional credit per procedural 3D scene. Changing video duration does not
create a new per-second fee. Quota and balance checks remain server-side.

Supply an `Idempotency-Key` to avoid duplicate submissions. The chosen duration
is part of the immutable specification; changing it with the same key is an
error. To change a queued or failed project's duration, edit a copy and submit a
new job. Retry retains the original specification and reserves credits again.

The request-body limit for preparation, project quotes and submissions is
512 KiB, sufficient for a complete script and its duplicated storyboard even
when Unicode text is escaped in JSON. Content-level limits still apply.

## Planning and automation

`POST /api/plan` and `POST /api/batch` retain the planning input name `duration`.
It now accepts any integer from 1 to 240 rather than only presets. Director
returns `target_seconds`, which the production service carries into each render.

`POST /api/strategy`, `POST /api/agent` and `POST /api/campaign` accept the same
optional planning `duration` (default 15 seconds). It is saved in each production
plan and remains present when a campaign dispatches a task and the user approves
its rendering. Rendering never authorizes live publishing.

## Render acceptance and result fields

The worker synthesizes and measures every scene, allocates an integer number of
30 fps frames, places complete narration on a 48 kHz PCM timeline, adds silence
only after speech, and AAC-encodes the complete timeline once. Explicit targets
reserve a brief 0.1-second tail per scene; legacy automatic timing retains a
0.55-second tail per scene. No speech is cut or silently sped up to force a fit.

Completed project objects expose:

| Field | Meaning |
| --- | --- |
| `target_seconds` | Chosen integer target, or `null` for automatic timing. |
| `timing_mode` | `target` or `auto`. |
| `duration` | Actual total video frames divided by 30. |
| `actual_frames` | Final inspected frame count; 7,200 for a four-minute video. |
| `fps` | 30. |
| `actual_durations` | Actual duration of each scene; totals the video duration. |
| `narration_seconds` | Total measured speech PCM duration before visual padding. |
| `container_duration` | Independently inspected final MP4 duration. |
| `output_resolution` | `1080x1920`. |

The final file must pass independent frame-count, audio duration, video duration
and container-duration checks before the job becomes `ready` and captures its
reserved credits. A fit failure includes the minimum whole seconds required
and suggests shortening the script or choosing a larger valid target. Failed
or cancelled jobs release the reservation.

Existing ready files remain available. Jobs queued by earlier versions are
checked by the new renderer before completion, so legacy automatic timing cannot
produce a newly accepted video over four minutes. No database migration is needed
for these JSON specification/result fields.

The downloadable `scene-manifest.json` records actual scene start/end frames and
the selected target. It is an internal AI Reels Studio format, not an official
HyperFrames schema or evidence of native HyperFrames execution.

## Keyframes and publication

The raw H.264 render uses a maximum 60-frame/two-second closed GOP. Scene changes
also begin a keyframe. Total duration and encoding keyframe interval are separate
settings; increasing the story to four minutes does not make the GOP four minutes.

Publishing still inspects the actual MP4 against each provider's requirements.
The studio's 240-second capacity does not expand provider limits. In particular,
Facebook Page Reels retains its 3–90-second preflight check. A mismatching video is
blocked with a platform-specific issue; it is not silently shortened or uploaded.

References: [FFmpeg libx264 options](https://ffmpeg.org/ffmpeg-codecs.html#libx264_002c-libx264rgb),
[Facebook Page Reels publishing](https://developers.facebook.com/documentation/video-api/guides/reels-publishing).
