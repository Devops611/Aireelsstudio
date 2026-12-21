# YouTube publishing — v2.1 pilot

The adapter uses the official resumable upload protocol, then polls the returned video ID. Local protocol and queue tests pass with controlled responses. No real channel upload or public visibility test was performed for this release.

## Operator setup

1. Enable YouTube Data API v3 in the Google project and configure the OAuth consent screen and a Web application client.
2. Register the exact redirect URI `PUBLIC_ORIGIN/social/callback/youtube`. The configured origin is authoritative; the request Host header never chooses a callback host.
3. Provide `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` and a persistent `SOCIAL_TOKEN_KEY` privately to the server. Generate a Fernet key once and preserve it with your secrets. Never put it in the page or source bundle.
4. The connector requests `youtube.upload` and `youtube.readonly`. The read scope is used to discover the current channel and inspect the upload's processing/privacy. Reconnect earlier upload-only grants to obtain the read scope.
5. An authorized workspace Owner/Admin connects through Google and explicitly discovers the channel. The server saves its ID, display name, connection generation and discovery time.
6. Keep `ENABLE_LIVE_PUBLISH=0` until the app/account configuration is ready. Enabling the operator gate does not approve any draft; every new publication still needs destination, audience and content approval.

The requested offline access can return a refresh token. Existing valid refresh grants are rotated with a database lease and compare-and-swap check. A missing, expired or revoked grant requires reconnection; app publishing status and Google permissions can affect access.

## User choices

The publisher chooses Private, Unlisted or Public explicitly, confirms whether the video is made for children, and answers the altered/synthetic-media disclosure. The app does not infer these legal/content decisions from the fact that it generated a video. Title is 1–100 characters. The description and hashtags share the 5,000 UTF-8 byte budget; text is rejected rather than silently truncated.

The studio pilot accepts an inspected MP4 up to 500 MB and 15 minutes. These are product limits, not a claim about the maximum YouTube service limits. The worker scales and pads when normalization is necessary, preserving duration and content.

## Upload and evidence

Ordinary OAuth member uploads do not accept a target channel ID. Immediately before the first write, the adapter reads `channels.list(mine=true)` and requires exactly the channel the user approved. A mismatch or ambiguous response stops before creating an upload session.

The adapter initializes a resumable session, validates the returned HTTPS upload host, streams the file in one PUT, and requires a valid uploaded video ID. It never follows an upload redirect to another host. Acknowledgment alone returns `processing`. Subsequent `videos.list` reads require matching video/channel IDs and inspect `status` plus `processingDetails`.

Completed processing records the actual privacy returned by the provider. A private result is shown as `uploaded_private`; other confirmed results use `published`. If the actual audience differs from the request, the detail explicitly flags the difference. A watch URL is constructed from the provider video ID; opening it as another viewer is outside these checks.

The current implementation uses the resumable protocol but does **not** persist a partial byte offset or automatically resume uncertain transfers. A possible write with no acknowledged outcome enters `review`; the user must inspect the channel before creating a replacement. Read-only status requests have bounded retry backoff. Never change the worker to repeat the initial POST/PUT indiscriminately.

## Validation and official references

`python -m unittest -v test_providers_youtube` exercises the real restricted transport with an in-memory HTTP opener: channel selection, disclosure encoding, streaming, upload host checks, missing/partial acknowledgments, processing, actual audience and fixed errors. Fixture bytes in these unit tests are not a media acceptance test. `scripts/publishing_pilot.py` additionally runs actual FFprobe and streams a rendered MP4 with simulated provider responses.

- [Resumable uploads](https://developers.google.com/youtube/data/guides/using_resumable_upload_protocol)
- [Uploading a video](https://developers.google.com/youtube/v3/guides/uploading_a_video)
- [videos.insert](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert)
- [Video resource and processing state](https://developers.google.com/youtube/v3/docs/videos)

Official documentation reviewed on 14 December 2026. Provider policies and access grants must be checked for the actual deployment. This guide does not claim all configured apps are approved for public publication.
