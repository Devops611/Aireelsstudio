# Meta publishing — v2.1 pilot

The adapters in `providers_meta.py` upload local rendered MP4 files through official Meta endpoints. Facebook supports Pages. Instagram supports professional accounts linked to a Facebook Page, using Facebook Login for Business. They return a publication result only after reading provider state; an accepted upload alone remains `processing`.

Implementation and fixture tests are complete. No live Meta account, app approval, upload or published post was used to verify this release. A configured app and an explicitly authorized pilot post are still needed for end-to-end provider verification.

## Connection and product setup

Use a Meta app configured for the selected product and authorized redirect URI. Facebook Page publishing needs `pages_show_list`, `pages_read_engagement`, `pages_manage_posts` and a Page token for a person with the `CREATE_CONTENT` task. The UI must explain sharing and offer Public visibility for Pages. [Facebook guide](https://developers.facebook.com/documentation/video-api/guides/reels-publishing)

For Instagram, request `instagram_basic`, `instagram_content_publish` and `pages_read_engagement`; Page discovery also uses `pages_show_list`. Discover the linked professional account server-side. Business Manager role assignments can require additional permissions, and Page Publishing Authorization or two-factor authentication can block publishing. General customer access depends on the app's access level and applicable Meta review. [Instagram publishing requirements](https://developers.facebook.com/documentation/instagram-platform/content-publishing)

Existing standalone Instagram Login connections must be reconnected through Facebook Login for Business for this local-upload adapter. The standard Instagram Login URL-upload route is a different flow. This pilot does not publish private/local media through a public video URL.

Set `META_API_VERSION=v27.0` explicitly in deployment. The module defaults to that version, verified against current documentation on 14 December 2026. A syntactically valid override is accepted, but compatibility with another version is not certified. Each checkpoint pins its original version. [Instagram media reference](https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media)

## Adapter contract

```python
preflight(provider, metadata, target, media)  # validated metadata; no I/O
start(provider, path, metadata, target, token, transport)
poll(provider, checkpoint, target, token, transport)
```

`provider` is `facebook` or `instagram`. Server-discovered destinations have these shapes:

```json
{"id":"12001","kind":"page"}
{"id":"17840001","kind":"instagram","page_id":"12001","login":"facebook"}
```

Metadata contains strings `title`, `description`, `hashtags`, plus the explicit choice `visibility: "public"`. `is_ai_generated` is a boolean and defaults to `true` for this studio. Instagram also accepts boolean `share_to_feed`, default `false`. The final caption combines title, description and hashtags. Unknown fields are removed, and invalid text is rejected rather than silently shortened.

The worker measures container, duration, dimensions, frame rate, size, codecs, pixel format, field order and audio sample rate, channel count, profile and bitrate. Duration is 3–90 seconds for Facebook and 3–900 seconds for Instagram, with a conservative 300 MB cap. Instagram captions are limited to 2,200 characters, 30 hashtags and 20 mentions. Provider-side account and rights checks still apply. [Instagram media specifications and caption parameters](https://developers.facebook.com/documentation/instagram-platform/instagram-graph-api/reference/ig-user/media)

Every Meta upload is encoded from the approved private input snapshot into 1080×1920 H.264, progressive `yuv420p`, constant 30 fps and closed 60-frame GOPs. The encoder scales and pads the whole image without cropping or shortening it. Existing audio becomes stereo AAC-LC at 48 kHz with a 192 kbps target. This exceeds Facebook's documented 128 kbps minimum and establishes its required 2–5 second closed GOP interval at two seconds. Basic stream metadata cannot establish GOP structure, so a matching H.264/AAC codec name does not skip encoding for Meta. [Facebook media requirements](https://developers.facebook.com/documentation/video-api/guides/reels-publishing)

The encoded output is probed again before upload. Its audio must measure at least 128 kbps: a bitrate target is not treated as proof of the final stream's bitrate. Missing audio fails preflight; no track is invented. Preflight reports the predicted encoding profile, while the worker validates the measured result. Compatible YouTube and LinkedIn files retain their existing fast path.

## Upload and confirmation

Facebook starts `/{page_id}/video_reels`, streams bytes to the returned `rupload.facebook.com/video-upload/...` endpoint, then submits `upload_phase=finish` and `video_state=PUBLISHED`. Polling reads the video's status. `ready` alone does not prove publication. A confirmed publishing phase produces the canonical `https://www.facebook.com/reel/{video_id}/` link. Its checkpoint records `url_source=canonical_video_id`; the link is constructed from the confirmed video ID, not returned as a permalink or browser-checked. [Canonical URL format maintained by Meta](https://github.com/meta/meta-embeds-for-wordpress/blob/main/README.md)

Instagram creates a REELS container with `upload_type=resumable`, streams the local file to `rupload.facebook.com/ig-api-upload/...`, and polls `status_code`. Only `FINISHED` permits `media_publish`. The returned media ID is persisted before a later permalink read. `PUBLISHED` without a captured media ID requires operator reconciliation, which prevents a second publish attempt. `ERROR` and `EXPIRED` are terminal. [Container state reference](https://developers.facebook.com/documentation/instagram-platform/instagram-graph-api/reference/ig-container)

A later Instagram poll requests `id,permalink,media_product_type`, validates the ID and Instagram host, removes tracking parameters, and returns `url_source=provider_permalink`. Scheduling is the parent worker's responsibility; adapters do not create provider-side schedules.

## Durability and validation

Every external write requires `transport.mark_write()` immediately before the request. The parent must persist its lease/write marker before permitting network activity. Successful adapter results contain a JSON-safe checkpoint, fixed descriptive text, remote ID and optional URL. The parent encrypts checkpoints. Tokens, raw responses and upload-session URLs are not retained in them.

Polling performs one bounded step and never sleeps. The adapters do not automatically retry writes or resume an uncertain byte transfer. If an initial multi-request upload stops after a possible external effect, the parent must hold it for review rather than silently start another upload. A saved Instagram media ID ensures subsequent reads cannot republish the container. Transport errors preserve the shared `ProviderTransportError` classification; provider error bodies are not exposed.

Run:

```bash
python -m unittest -v test_providers_meta
python -m unittest -v test_meta_normalization
```

The 30 fixture tests verify both workflows, publication states, destination/version binding, fresh write fences, URL restrictions, metadata/media validation, sanitized errors and duplicate prevention. Two run through the actual common transport with a recording fake HTTP opener, checking encoded requests and streamed bytes. They use controlled responses, opaque temporary local bytes and a network-denying fixture guard. They validate adapter behavior, not live Meta eligibility or acceptance of a rendered file.

Four additional tests use actual FFmpeg and FFprobe on a generated five-second fixture. They verify the measured audio/video profile, retained duration, portrait padding, two-second keyframes with IDR access points, and early rejection of media with no audio. These require local FFmpeg/FFprobe and make no provider requests.
