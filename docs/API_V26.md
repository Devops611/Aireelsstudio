# v2.6 API — Style Library & Production Review

This release extends the existing scene-direction and measured-frame contracts.
The new catalog performs local reads only. It does not execute native programs,
request generated imagery, download assets or send narration to a third party.

## Catalog and provenance

`GET /api/style-library` and `GET /api/style-library/{id}` require authentication,
the selected workspace's `read` permission and any configured email verification.
The `X-Workspace-ID` consistency check applies. Revoked membership is checked by
the workspace database scope. Viewers can browse; preparing/rendering still
requires `content.write`. Non-read methods return 405.

The catalog contains 630 unmodified recipe JSON files and 15 families from:

- Repository: https://github.com/petergpt/cpp-3d-styles
- Revision: `839fc738a85513fc7bd14fb36076029e3d6ac89f`
- Directory: `skills/code-to-video-cpp/library/recipes`
- License: original MIT notice retained in `style_library/LICENSE`.

`style_library/UPSTREAM.json` is preserved from the approved read-only reference
skill and describes that source package. This application copies its recipe data,
notice and provenance only; its own runtime catalog is `style_catalog.py`.
No upstream lookup/build/extraction script, C++ source or binary is bundled.

The catalog verifies numeric filenames, embedded IDs, five colors per record,
provenance and a digest over the exact recipe bytes on first use. It caches
immutable records and returns independent dictionaries/lists to callers.

### List and search

```http
GET /api/style-library?q=grey%20clay&family=Sculpture&page=1&limit=12
```

| Parameter | Contract |
| --- | --- |
| `q` | Optional text, at most 120 characters. All normalized whitespace-separated literal terms must match indexed fields. No wildcard/regex/model search. |
| `family` | Optional exact known family, or empty. Available families are returned with each page. |
| `page` | Integer 1–1000, default 1. Pages past the results return an empty list. |
| `limit` | Integer 1–24, default 12. |

Unknown or duplicate query parameters, invalid integers, unknown families,
out-of-range IDs and malformed detail paths return 400. Detail requests take no
query parameters. The raw query is bounded before parsing.

Results contain `items`, `total`, `catalog_total`, `page`, `limit`, `has_more`,
`families` and `source_revision`. Each item contains `id`, `title`, `family`,
`mood`, `signature`, `palette` and `source_url`. Palettes use uppercase `#RRGGBB`.
Titles/aliases/tags rank before long description matches; ties use numeric ID.
This ranking is not a semantic-confidence score.

A small explicit Bengali vocabulary maps কাগজ→paper, কাচ→glass, নিয়ন→neon,
পানি/জল→water, ধাতু→metal, কাঠ→wood and সোনা→gold. Other words are literal;
the entire catalog is not machine-translated.

### Detail

```http
GET /api/style-library/603
```

In addition to the summary fields, detail returns `original_subject`,
`construction`, `surface`, `lighting`, `movement` and `source_revision`.
The public `title` maps to the upstream reusable `style` name; `original_subject`
maps to the original example action. These examples never replace user narration.
Source URLs identify an exact JSON file at the pinned commit.

## Scene selections

```json
{
  "title": "Choose your model",
  "script": "Choose the model that fits your task.",
  "target_seconds": 17,
  "pacing_mode": "natural",
  "style": "cinematic",
  "storyboard": [{
    "narration": "Choose the model that fits your task.",
    "visual_kind": "model",
    "headline": "Choose your model",
    "style_recipe_id": 603,
    "style_recipe_mode": "palette"
  }]
}
```

The optional fields pass through `/api/script/prepare`, project quote, submission,
the durable render specification and exported scene manifest.

| Field | Contract |
| --- | --- |
| `style_recipe_id` | JSON integer 1–630; boolean, float, string and null IDs are rejected. |
| `style_recipe_mode` | `reference` or `palette`. Omitted mode defaults to `reference` only when an ID is present. Mode without ID is rejected. |

Omit both fields to clear a selection. Unselected legacy scenes acquire no new
defaults, preserving their prior canonical request fingerprint. Selection and
mode are render inputs: reusing an idempotency key after changing them conflicts.
Explicit/default reference mode canonicalize identically.

Client-supplied detail, source claims, review objects and generated palette
receipts are not trusted. The canonical scene keeps only the validated ID/mode
alongside existing subject/headline/timing fields. Recipe selection adds no
render-credit surcharge. Existing active cube/torus billing rules still apply.

### Preparation review

Only selected scenes receive `style_review`, derived from local pinned data:

```text
{ ...canonical detail,
  mode: "reference" | "palette",
  narration: <the current complete scene narration>,
  review_required: true,
  geometry_applied: false }
```

Preparation preserves the script, ordering, authored subject and headline. It
does not synthesize audio or render a style. Source example subject is displayed
separately from current narration. Changed scene text invalidates its prepared
review; stale detail/search responses cannot overwrite current choices.

### Color precedence

1. Start with the built-in project palette.
2. A validated uploaded reference style can replace that base palette.
3. `reference` mode retains the base colors exactly.
4. `palette` mode uses recipe swatch 1 as background, then the remaining swatch
   with the greatest sRGB luminance contrast as accent. If contrast is below 3:1,
   choose the better of white/black and record the adjustment.
5. Reset to the base palette for every next scene before applying its own choice.

Headline contrast follows the existing separate renderer rule. This 3:1 accent
choice is not a claim that every generated graphic or caption satisfies a full
accessibility standard. The same color helper is used by rendering and receipt
validation, so a worker cannot substitute a different recipe palette in its report.

## Completed receipt and queue acceptance

`visual_sync.scenes[i].style_reference` exists only for selected scenes:

```json
{
  "id": 603,
  "title": "Grey clay render",
  "mode": "palette",
  "source_revision": "839fc738a85513fc7bd14fb36076029e3d6ac89f",
  "source_url": "https://github.com/petergpt/cpp-3d-styles/blob/839fc738a85513fc7bd14fb36076029e3d6ac89f/skills/code-to-video-cpp/library/recipes/603.json",
  "palette_applied": true,
  "background": "202529",
  "foreground": "B8B9B4",
  "contrast_adjusted": false,
  "geometry_applied": false,
  "direction_status": "reference_only"
}
```

The `direction_status` concerns construction/material/light/motion directions;
the independent `palette_applied` flag records actual color use. This example
does not mean a clay chameleon or any native clay geometry was rendered.

The worker receipt must exactly match the saved scene selection and base palette.
Missing fields, extra claims, wrong provenance/colors, contradictory modes,
boolean-as-number substitutions and receipts on unselected scenes are rejected.
A project with a selected recipe requires a complete valid `visual_sync` report
before assets are promoted or credits captured. Older worker results without that
report remain accepted only for projects without selected recipes.

`visual_sync` retains `ai-reels-studio.visual-sync.v1` as a compatible optional
extension. Internal interchange manifests now use
`ai-reels-studio.scene-manifest.v2.6`. Native HyperFrames execution is still pending.

## Production review and preview binding

The frontend checklist summarizes the current preparation, heuristic fit,
automatic/abstract visual choices, audio mute settings, caption precision and
recipe modes. It uses existing local fields and the server's current quote. It
does not introduce a quality score, external call, extra credit or approval step.
Narration at volume zero is called out; fully muted narration/music/effects are
identified separately. Users can intentionally render silence.

Editor scene navigation seeks a completed video only when all media-affecting
inputs match: narration/order, subject/headline, scene minima, transitions, recipes,
project/reference palette, target/pacing, voice, captions and audio mix. A title
change alone does not invalidate media. Changing settings leaves the completed
video available, with a visible explanation that those edits are not in that file.
Separate rendered-scene buttons always use the selected MP4's measured frames.

## Reproduce

```bash
python -m unittest test_style_catalog test_style_integration \
  test_style_library_frontend test_studio_review_frontend -v
python scripts/verify_style_library.py --output ./style-library-check
```

The acceptance script renders two identical four-scene scripts through real
local authentication, queue, worker and FFmpeg. It compares decoded AAC audio,
scene timing, sampled decoded pixels, palette backgrounds, caption wording,
1080p/30fps/AAC output, two-second GOP bounds, idempotency and captured credits.
It uses offline English narration; no provider, GPU or live social account is used.
