# LinkedIn publishing in v2.1

This adapter implements an organic **member video post** using LinkedIn's Videos and Posts APIs. It is wired through the shared provider transport and publishing queue; its tests use controlled protocol responses. No real LinkedIn account was connected or posted to during development.

## Account and configuration

The server must provide `LINKEDIN_API_VERSION` as an explicitly selected, currently supported `YYYYMM` version. A missing or malformed value blocks preflight. The adapter supplies that value and Rest.li protocol `2.0.0` on API requests; an in-progress upload retains its selected version in the encrypted checkpoint.

The member needs the application's approved publishing product and a token granting `w_member_social`. The gateway discovers the authenticated member and binds its person URN as the selected target. An author cannot be supplied through editable post metadata. Organization, sponsored and advertising posts are outside this adapter's release scope. LinkedIn applies its own permissions in addition to the studio's workspace role checks. [Videos API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/videos-api?view=li-lms-2026-11) documents member/organization ownership and publishing permissions.

The operator and user must explicitly enable and approve live publishing through the application. Installing this adapter or opening its configuration page is not consent to publish.

## Approved content

The user chooses **PUBLIC** or **CONNECTIONS** visibility. There is no default to public. A title is required; the description and validated hashtags become commentary. Plain text is escaped for LinkedIn's reserved Little Text syntax, while hashtag inputs become hashtag elements. Input cannot insert an author or another media reference. See [Little Text format](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/little-text-format?view=li-lms-2026-11).

Preflight takes the actual probed local video information. This pilot conservatively accepts MP4, 75,000–500,000,000 bytes, and 3–1,800 seconds. The limits intentionally use the stricter high-level video range in the official documentation even though a schema field describes a larger maximum. The studio also bounds title, encoded commentary and hashtag count; these are explicit application limits rather than a promise about all LinkedIn products.

A short reel below three seconds needs to be extended and rendered again. Preflight does not silently change visibility, commentary or the approved target.

## Upload and publication flow

1. Initialize a video upload for the selected person with the local byte count.
2. Validate every returned inclusive byte range before uploading any part. Ranges must start at zero, be contiguous, have no overlap and cover the whole file.
3. Stream each exact byte range to the returned, allowlisted LinkedIn HTTPS upload endpoint. Access tokens are not forwarded to signed upload URLs. Retain the returned ETags in provider order.
4. Finalize the upload with the video URN, upload token and ETags.
5. Save an encrypted processing checkpoint. A later worker turn reads the video state once; it does not sleep or repeatedly poll inside the adapter.
6. Once the provider reports the video available and confirms the expected owner, submit one Posts request using the approved target, visibility and metadata.

The flow follows the official [Videos API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/videos-api?view=li-lms-2026-11) and [Posts API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api?view=li-lms-2026-11) protocol. Captions are already burned into the rendered reel; this release does not separately upload a LinkedIn caption file or thumbnail.

## Status and uncertainty

The processing checkpoint contains the approved member, video identifier, version and metadata. It never contains the access token, upload token or signed upload URLs once finalization completes. Every remote mutation calls the transport's durable write fence immediately before the request, so a worker that has lost its lease cannot continue writing.

A provider processing failure ends without creating a post. An unknown media state requires review. Transport failures are propagated to the queue, which must distinguish a safe read retry from an uncertain external write. The adapter itself never retries uploads or post creation. If a create response is missing its post identifier, an operator must inspect LinkedIn before any further publishing attempt.

A successful Posts response supplies a `share` or `ugcPost` URN in `x-restli-id`. The result records that identifier and a derived LinkedIn feed URL for review. **“Published” in this adapter means LinkedIn accepted the create request.** It does not mean the URL was opened or public visibility was independently verified. Reading member posts requires the separately restricted `r_member_social` permission, so the adapter does not assume that permission. [Posts API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api?view=li-lms-2026-11) describes both the create response and read permissions.

## Tests

Run:

```bash
python -m unittest -v test_providers_linkedin
```

Fifteen protocol tests cover exact range streaming, ordered ETags, required headers, processing before publication, target/owner binding, explicit visibility, plaintext escaping, multilingual hashtags, approved endpoint validation, missing identifiers, no token leakage, and no retry after an uncertain create. They also check malformed files/ranges, expired URLs, missing ETags, invalid media and API-version configuration.

These tests establish local adapter behavior under controlled responses. A real provider pilot still requires an approved app, authenticated target, granted permissions, a selected API version and an explicitly approved post.
