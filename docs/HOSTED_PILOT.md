# Hosted pilot deployment foundation

`deploy/compose.pilot.yaml`, `deploy/Caddyfile` and `deploy/pilot.env.example` form a reviewable **single-host reference profile**. They configure a TLS edge proxy, an internal gateway, independent render workers, a common private state directory, and an externally provisioned PostgreSQL service with certificate-validated TLS.

These files have been parsed and checked against their configuration contracts. They have **not** been built with Docker, issued a certificate, deployed to a domain, or connected to real SMTP/database/social accounts as part of this release. The profile is a starting point for a controlled pilot, not evidence of a completed hosted launch.

## Topology and responsibilities

| Component | Profile behavior | Operator responsibility |
| --- | --- | --- |
| Caddy edge | Publishes ports 80/443, obtains HTTPS for the configured hostname, proxies to the API, replaces `X-Real-IP`. | Own the domain, point DNS to the host, permit certificate challenges, select/pin an approved Caddy image and verify TLS. |
| Gateway | Internal port 8000 only; strict production configuration; secure cookies and verified accounts. | Provide tested credentials/keys, bootstrap an administrator and review initial access. |
| Render workers | Same image and state mount; can scale on this one host. | Size CPU/RAM/disk and confirm renders under chosen resource limits. |
| PostgreSQL | External service in `DATABASE_URL`, with `sslmode=verify-full` and a mounted CA certificate. | Provision a dedicated database and role, trusted certificates, private networking and backup/restore. |
| Shared state | Private host directory mounted at `/data` in API and workers; never mounted into the proxy. | Preserve ownership, available space and a coherent backup with the database. |
| Email | SMTP/TLS and a durable mail worker. | Configure sender/relay credentials and verify delivery to a controlled account. |
| Publishing | Disabled by default in this profile. | Complete provider setup, grants and a deliberate review of any publishing action. |

This is one Docker host. A bridge network and a bind mount do not provide multi-host storage, high availability or a disaster recovery service.

The root `compose.yaml` is the local SQLite development profile. `compose.cloud.yaml` is a PostgreSQL development profile whose bundled PostgreSQL service has no TLS configured. Both bind the API to host loopback and trust no forwarded client headers. Neither satisfies strict production startup merely by changing `STUDIO_ENV`. This hosted profile retains the production guard, HTTPS origin, secure cookies, verified accounts, SMTP encryption, shared application key, non-sandbox billing and `verify-full` PostgreSQL TLS with a trusted CA.

## Prepare configuration

From the application directory:

```bash
cp deploy/pilot.env.example deploy/pilot.env
chmod 600 deploy/pilot.env
```

Edit the private file through your normal configuration/secret-management workflow. Do not paste its values into chat, source control or shared logs. The template supplies no usable application keys or provider credentials, so the production startup guard should reject it until completed.

Set the hostname without a scheme or path. The profile sets `PUBLIC_ORIGIN=https://<hostname>` and must match the URL used in the browser and registered OAuth redirect URIs.

Create the private `STUDIO_STATE_HOST` directory for UID/GID 1000, which the application image uses. Existing content must be owned/accessed appropriately. Do not change ownership recursively on an unrelated directory. The container filesystem is read only except for state and a bounded temporary filesystem; application source is baked into the image.

Place the PostgreSQL service's trusted CA certificate at `deploy/postgres-ca.pem`. This is a certificate, not a fabricated placeholder or a reason to disable verification. The profile mounts it at `/run/secrets/postgres_ca`; `DATABASE_URL` uses that path as `sslrootcert`. Its hostname must match the certificate. The database password in a URI must be percent-encoded when it contains reserved characters.

The profile reads application values from the private environment file because the application consumes environment variables. Docker Compose exposes environment settings to processes and operators with container inspection privileges; its environment file is **not** a secret manager. Production operators can inject the same variables from their established secret-management system. The CA file uses an explicit Compose secret mount. File-backed Compose secrets inherit host-file access behavior, so make the public CA readable by the container's service user without exposing unrelated private keys.

Keep `STUDIO_SECRET_KEY` and `SOCIAL_TOKEN_KEY` unchanged when restoring existing ciphertext. Use a separate backup key. SMTP is required for production verification/recovery. `BILLING_MODE=disabled` is the default; Stripe remains explicitly test-only when selected.

## Configure selected publishing providers

The root `.env.example` and `deploy/pilot.env.example` list the exact variables read by the server. Each Compose profile now passes all four implemented providers' OAuth credentials, API versions and queue settings. Live publishing remains disabled by default through an operator-controlled `ENABLE_LIVE_PUBLISH=0`; the setting is configurable for an explicitly reviewed pilot. Supplying OAuth credentials alone does not approve a post.

Set a persistent, valid Fernet `SOCIAL_TOKEN_KEY` before connecting accounts. Use the same value for every gateway/publisher process and retain it for recovery because it encrypts saved authorization and publishing checkpoints. Client secrets, access/refresh tokens and encryption keys stay on the server. The browser's Connect action uses the server OAuth flow; it does not receive those secrets.

Register these exact callbacks beneath the configured `PUBLIC_ORIGIN`:

| Provider | Server credentials | Callback path | Required deployment choice |
| --- | --- | --- | --- |
| YouTube | `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` | `/social/callback/youtube` | Google OAuth web application with YouTube Data API enabled. |
| Facebook | `FACEBOOK_CLIENT_ID`, `FACEBOOK_CLIENT_SECRET` | `/social/callback/facebook` | Meta app ID/secret; Page destination; `META_API_VERSION=v27.0`. |
| Instagram | `INSTAGRAM_CLIENT_ID`, `INSTAGRAM_CLIENT_SECRET` | `/social/callback/instagram` | Meta app with Facebook Login for Business; linked professional account; `META_API_VERSION=v27.0`. |
| LinkedIn | `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET` | `/social/callback/linkedin` | Member publishing product and an explicit supported `LINKEDIN_API_VERSION`. |

For YouTube, enable the YouTube Data API for the selected Google project and create a **Web application** OAuth client. Register the complete HTTPS callback shown above, configure the consent screen for the intended pilot users and grant the studio's `youtube.upload` and `youtube.readonly` scopes. Discovery reads the authenticated channel; an API key alone does not authorize uploads. The server requests offline authorization to support refresh tokens when Google grants them. See [YouTube authorization setup](https://developers.google.com/youtube/data/guides/authentication) and [Google web-server OAuth](https://developers.google.com/identity/protocols/oauth2/web-server). The approved post must explicitly choose its audience, made-for-children setting and synthetic-media disclosure.

For Meta, Facebook publishing targets a Page. Instagram publishing uses the linked professional account through **Facebook Login for Business**; enable that product for the Instagram app. The optional `FACEBOOK_LOGIN_CONFIG_ID` and `INSTAGRAM_LOGIN_CONFIG_ID` select saved login configurations. Configure them to issue **User access tokens** and include the necessary assets and permissions: the studio discovers targets through `/me/accounts`. A configuration ID replaces the flow's `scope` parameter, so its configuration must include `pages_show_list` and `pages_read_engagement`, plus `pages_manage_posts` for Facebook or `instagram_basic` and `instagram_content_publish` for Instagram. Business Integration System User tokens are outside this discovery flow. Review [Meta's login configuration requirements](https://developers.facebook.com/documentation/facebook-login/facebook-login-for-business) and [META_PUBLISHING.md](META_PUBLISHING.md) for account roles, app review, supported media and publication confirmation. Both Meta credentials may refer to the same approved app when it is configured for both callbacks.

For LinkedIn, configure the app's member publishing access and OpenID Connect identity flow. The studio requests `openid`, `profile` and `w_member_social`; it binds the discovered member as the author. Set `LINKEDIN_API_VERSION` explicitly; the templates show `202611`, which is a deployment example that the operator must review against supported provider versions before use. There is no implicit version fallback in the adapter. Organization and advertising posts are outside this release. Choose `PUBLIC` or `CONNECTIONS` visibility explicitly. See [LINKEDIN_PUBLISHING.md](LINKEDIN_PUBLISHING.md).

Keep `PUBLISH_WORKER=0` during initial hosted setup and recovery. After reviewing pending jobs and obtaining approval for the intended live post, an operator can set `PUBLISH_WORKER=1` and `ENABLE_LIVE_PUBLISH=1`, then restart the API so the values take effect. Every queued post still needs a current server-discovered target, valid media/metadata and the explicit application approval required by the publishing engine. The gate controls remote publishing writes; connecting an account or refreshing/discovering authorization is a separate provider action. No provider login, upload or post was performed while preparing these templates.

`PUBLISH_CONCURRENCY=2` and `PUBLISH_LEASE_SECONDS=90` are the defaults. The engine accepts concurrency from 1 to 8 and a lease from 30 to 600 seconds. Adjust these for the controlled pilot's capacity; changing a lease does not authorize replaying an uncertain upload. Review jobs marked for reconciliation before retrying. The local development profiles start the publishing queue by default but still leave the live publishing gate off; both controls can be set explicitly in their environment file.

## Trusted proxy rate limiting

Without proxy awareness, every request arriving through one reverse proxy would share its source address and therefore one authentication rate-limit bucket. v2.1 uses `proxy_context.client_ip(peer, headers)` with an explicit trust list:

- Only a socket peer matching `TRUSTED_PROXY_CIDRS` can supply `X-Real-IP`.
- Caddy **replaces** that header with its immediate numeric client address.
- Direct callers, malformed values, duplicate headers, address lists, hostnames and port-bearing strings do not control the effective client IP.
- The application does not interpret `Forwarded`, `X-Forwarded-For`, CDN headers or multi-proxy chains.
- Invalid trust configuration fails closed; it does not cause the application to trust every peer.

The profile gives Caddy a static address, `172.30.71.2`, and trusts only that `/32`. The API has `172.30.71.3`. Choose a non-overlapping private subnet and update `PILOT_SUBNET`, `PILOT_PROXY_IP` and `PILOT_API_IP` together if those defaults conflict with the host or VPN. Do not replace the trusted proxy with `0.0.0.0/0` or trust a whole public client network.

This topology assumes Caddy is the first HTTP proxy. Adding a CDN, load balancer or another edge changes the trust boundary and requires explicit configuration and tests; the application does not automatically trust forwarded chains.

## Review and start a controlled pilot

Validate the assembled configuration without printing all expanded secret values:

```bash
docker compose --env-file deploy/pilot.env -f deploy/compose.pilot.yaml config --quiet
```

Review the source configuration, version/digest choices, credentials, DNS, firewall and state/backup paths before starting it. For a pilot that has completed those preparations:

```bash
docker compose --env-file deploy/pilot.env -f deploy/compose.pilot.yaml up -d --build --scale worker=2
```

Caddy's automatic HTTPS requires reachable DNS/challenge conditions. Use its documented staging ACME configuration when rehearsing certificate acquisition to avoid unnecessarily consuming production issuance limits. This example does not create DNS records, purchase a domain, configure a managed database or supply mail credentials.

The initial profile keeps `PUBLISH_WORKER=0` and `ENABLE_LIVE_PUBLISH=0`. The mail worker is enabled so a real configured pilot can verify an operator account; starting the profile with real SMTP credentials intentionally enables account-email delivery. Do not enable it against real recipients during a restore rehearsal unless that delivery is intended.

Check the HTTPS `/healthz` and `/readyz` endpoints, then create and verify an operator account. Put its exact account ID in `ADMIN_USER_IDS` and restart the API. A workspace Admin role does not grant server diagnostics. Review **Connection diagnostics**, then run a controlled render and verify its account/workspace isolation, media download and credit settlement.

Caddy does not expose the state directory as a static site. The gateway's authenticated media handlers remain the only application media path. Access logging is not enabled in the reference Caddyfile because verification, recovery and OAuth callback URLs may contain one-use secrets. Any added observability must redact query strings and credentials before storing or sharing logs.

## Backup and restore rehearsal

Read [BACKUP_RESTORE.md](BACKUP_RESTORE.md). The automatic encrypted helper is for stopped SQLite deployments. The hosted PostgreSQL profile requires an operator-managed database dump/snapshot and a matching stopped state/key snapshot. Restore into a new database and a new state directory, with publishing/mail delivery disabled; then validate access, row counts, balances and actual media before resuming services.

A `/readyz` pass proves a database read from the gateway. It does not prove that SMTP delivers, every worker mounts the same files, an S3 archive can be restored, or a social platform accepts an upload. Provider checks and the complete recovery rehearsal must be recorded separately.

## Validation in this release

- YAML was parsed; expected API/worker/proxy services, strict environment values, internal-only API port, CA mount and static trusted-proxy address contract were checked.
- All three profiles and both environment templates were checked for provider credentials, optional Meta login configuration IDs, API versions, configurable publishing gate and queue limits. The hosted environment passed the current offline production startup policy with synthetic credentials for both live-gate values; enabling the gate correctly retains an unverified-publishing warning. This does not validate a certificate or real credentials.
- Four proxy unit tests cover trusted/untrusted peers, IPv4/IPv6, malformed/duplicate headers, broad/invalid configuration and fail-closed behavior.
- Actual encrypted SQLite/media/keys backup/restore tests passed, including WAL preservation and unsafe archive rejection.
- No container image was built; no Caddy binary/TLS runtime, managed PostgreSQL, actual email inbox, remote backup service or hosted domain was exercised.

Primary references consulted 14 December 2026:

- [Caddy: reverse proxy and upstream header control](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)
- [Caddy: automatic HTTPS requirements](https://caddyserver.com/docs/automatic-https)
- [Docker: using Compose in production](https://docs.docker.com/compose/how-tos/production/)
- [Docker: environment files and service configuration](https://docs.docker.com/reference/compose-file/services/)
- [Docker: Compose secret mounts](https://docs.docker.com/compose/how-tos/use-secrets/)
- [PostgreSQL 16: dump/restore](https://www.postgresql.org/docs/16/backup-dump.html)
