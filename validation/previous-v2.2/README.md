# v2.2 validation evidence

Start with release-validation.json and ../RELEASE.md. The complete final discovery run passed 370 tests with zero failures, errors or skips. It includes the duration-policy, real-media timing, real glyph-layout, HTTP and actual-JavaScript contract tests. The Node/DOM suite contains eight contract groups; those groups are part of one unittest case and are not added again to the 370-test total.

custom-duration-validation.json records the final actual HTTP/queue/offline-voice/FFmpeg pipeline. Both the 17-second and 240-second outputs have matching audio, video and container durations. Script words and SRT words match; scene manifests cover all frames. A one-second request with eight seconds of required narration fails and releases its reservation.

The 240-second demo contains 146.40025 seconds of measured narration, with visual holds filling its selected length. It is a duration-capacity check, not a claim of 240 seconds of continuous speech. Both demos use offline English narration. The full 240-second MP4 is supplied separately; its SHA-256 is in the receipt. The small 17-second MP4 and scripts/captions/manifests are included under ../demo/.

layout-bounds.json contains eight real FFmpeg glyph-pixel checks. long-scene-preview.png shows the exact long paragraph with separated captions. duration-render.json and long-scene-layout.json are focused receipts; their tests are already included in the full-run total.

Previous release receipts are retained only in previous-v2.1/ and previous-v2.0/. PostgreSQL migration, prior concurrent-worker and backup rehearsals remain historical. v2.2 adds no database tables or columns.

Provider response tests are simulated. No live social post, external email, real charge, hosted deployment or native HyperFrames execution is claimed. JavaScript/DOM/HTTP checks are not a rendered-browser test.
