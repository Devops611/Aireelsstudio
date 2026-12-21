# Studio Workbench API — v2.7

The existing session, Origin/CSRF, workspace-selection and role checks apply. UI requests use the gateway-injected workspace scope. Reads require current workspace access; content changes require `content.write`. A revoked role or stale active-workspace header is checked again inside the mutation authorization boundary. Provider credentials never belong in a draft document.

## Routes and capabilities

Authenticated `/` and `/studio` serve `workbench.html`. `/dashboard` serves administration; `/creator` retains the classic creator. Static controller assets include `/workbench.js`, `/workbench-model.js` and `/workbench.css`.

`GET /api/video/capabilities` now includes:

```json
{"studio":{"drafts":true,"media_upload":true,"generative_video":false,"aspect_ratios":["9:16"],"independent_audio_clips":false,"source_audio":"muted"}}
```

## Drafts

| Request | Response |
| --- | --- |
| `GET /api/studio/drafts` | Current workspace summaries, newest first: id, title, revision, created_at, updated_at |
| `GET /api/studio/drafts/{id}` | Full authoring document and revision |
| `POST /api/studio/drafts` without id | 201; new immutable identifier and revision 1 |
| `POST /api/studio/drafts` with id + expected_revision | 200; atomic revision increment, or 409 on a stale revision |

IDs are 32 lowercase hexadecimal characters. A missing or inaccessible draft returns 404. Unsupported item mutations/methods and query parameters are rejected. Lists contain at most 200 drafts per workspace. One canonical document is limited to 128 KiB.

Minimal create example:

```json
{
  "document": {
    "settings": {
      "title": "My story",
      "script": "Use your own footage to tell a clear story.",
      "target_seconds": 30,
      "pacing_mode": "natural"
    },
    "scenes": []
  }
}
```

The server supplies defaults for supported omitted settings. Update with the complete authored document and its expected revision:

```json
{"id":"<32-hex-draft-id>","expected_revision":1,"document":{"settings":{"title":"Updated story","script":"Complete narration.","target_seconds":30},"scenes":[]}}
```

Allowed settings: `title`, `script`, `target_seconds`, `pacing_mode`, `style`, `transition`, `language`, `reference_style`, `voice_provider`, `voice_gender`, `speed`, `alignment`, `caption_mode`, `voice_volume`, `music_volume`, `music`, `sfx`. Allowed scene fields: narration, duration, transition, visual, visual_kind, headline, style_recipe_id, style_recipe_mode, media_asset_id, media_fit, media_start. Unknown keys are rejected. Drafts may be incomplete, empty or temporarily out of alignment; draft saving does not grant render validity. The server still enforces 12,000 script characters, 40 scenes and 300 narration characters per scene.

Draft revision control is optimistic concurrency, not a version-history service. The UI saves once explicitly, then debounces further edits for about 1.8 seconds. A conflict stops autosave and offers a new copy. A response never replaces edits made after that save began. New/Open/Edit copy preserve the current document and refuse replacement when newer unsaved edits remain.

## Visual media

`POST /api/studio/media` accepts raw file bytes, not JSON or multipart form data. Set `X-File-Name` to a percent-encoded basename and optionally `X-Media-Kind` to `auto`, `image` or `video`. The supplied MIME type is not trusted as proof of format.

`GET /api/studio/media` lists owned metadata. `GET`/`HEAD /media/{id}/content` serves the current workspace's source bytes with existing range handling. Missing/cross-workspace IDs return 404. Source links are authenticated, not public sharing URLs.

Limits: 100 MiB per file, 500 assets per workspace, 8192 pixels per side, 36 million pixels overall, and at most 240 seconds for video. Accepted source containers are PNG, JPEG, MP4, QuickTime MOV and WebM, with the bounded codec list in `studio_media.py`. Probe and first-frame decode are bounded; source paths/URLs are not accepted from clients. Two simultaneous media probes are permitted per gateway process.

The immutable metadata includes `id`, `name`, `kind`, `mime_type`, `extension`, `bytes`, `sha256`, `width`, `height`, `duration`, `has_audio`, `codec`, `created_at`. Source dimensions and audio presence do not imply semantic correspondence to narration.

## Bind an asset to a scene

Add these fields to the existing storyboard used by prepare/quote/render:

```json
{
  "narration": "Complete narration for this scene.",
  "headline": "A concise headline",
  "media_asset_id": "<32-hex-media-id>",
  "media_fit": "contain",
  "media_start": 0
}
```

`media_fit`: `cover` or `contain`, default cover. `media_start`: finite source seconds, default zero; images require zero, video must retain at least one frame after the chosen start. Omitting `media_asset_id` requires omitting its companion fields. The existing complete-script prepare endpoint resolves workspace ownership when called through the gateway. Quote and render validate it again.

Validated server metadata becomes the top-level `media_assets` binding. A client-supplied media-assets map cannot authorize storage access. The render queue canonicalizes its source hash, size, format and dimensions. Each worker stages hash-checked copies under fixed private filenames before rendering. Job source JSON contains no host filesystem paths.

Imported video audio is always muted. Narration is synthesized/measured through the existing engine, then assembled as complete 48 kHz PCM and encoded into the final output. Short source clips freeze their last decoded frame; still images hold throughout the scene. Recipes may color overlay/letterbox elements; they do not transform uploaded media into new style geometry.

## Completion receipts

The scene manifest schema is `ai-reels-studio.scene-manifest.v2.7`. It includes media bindings and the existing measured frame-aligned timeline. Native HyperFrames rendering remains a separate future integration.

Each imported scene's `visual_sync` entry identifies `kind: imported_media`, `source: library`, and a `media_source` object with:

- id, sha256, kind, fit and start_seconds;
- source_duration_seconds and `source_audio: muted`;
- end_behavior (`hold_image` or `freeze_last_frame`);
- planned_frozen_tail_seconds;
- `palette_scope: overlay_and_letterbox`;
- `semantic_match_verified: false`.

The queue validates these receipts against the immutable job before completion/credit capture. `planned_frozen_tail_seconds` describes the allocation derived from source duration; it is not an independently measured aesthetic or semantic quality score.

## Storage and operation

Startup adds `studio_drafts`. Its table is in the 40-table current migration inventory. SQLite backup/restore includes the database and workspace media bytes. Media lives under `STUDIO_STATE/<workspace>/media/<asset>/`; do not expose that directory through a public static server. Gateway and workers must share durable state storage. State/cache/credentials are excluded from the source release archive.

The focused tests are `test_studio_drafts.py`, `test_imported_media.py`, `test_workbench_http.py`, `test_workbench_frontend.py`, `test_workbench_storage.py` and `tests/workbench_client.cjs`. Actual local acceptance can be reproduced with `python scripts/verify_workbench.py --output ./validation-local`; adding `--reference-image /absolute/path/reference.png` uses a local reference image. This invokes the offline renderer and isolated test accounts, not a real paid provider.
