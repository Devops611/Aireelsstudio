# v2.1 validation evidence

Start with `release-validation.json` and `../RELEASE.md`. Current receipts are in this directory. Inherited v2.0 receipts are under `previous-v2.0/` and are historical.

The full 318-test run and subsequent 15-test UI/HTTP run represent 319 distinct test cases; the 14 HTTP cases were repeated. The final UI rerun includes the draft snapshot race fix. PostgreSQL reruns and separate media/recovery rehearsals are reported independently. Provider replies, IDs and URLs in publishing-pilot.json are simulated; no live account upload occurred.

No rendered-browser, Docker/Caddy runtime, hosted TLS, external inbox, live billing or remote storage write verification is claimed.
