# Security Policy

Pier talks to the Docker daemon and probes ports on your LAN, so please read this before deploying.

## What the app does with your Docker socket

- It mounts `/var/run/docker.sock` **read-only** and only issues `GET` requests (`/containers/json`, `/containers/{id}/json`, `/images/json`). It never starts, stops, rebuilds, deletes or reconfigures containers.
- It never sends container environment variables, labels or config anywhere except to its own HTTP API responses.

## What you must accept

- **Mounting `docker.sock` is equivalent to giving the container root on the host**, regardless of how well-behaved the application is. If an attacker can reach Pier *and* Pier has an SSRF-style bug, that is host-level risk. Treat the socket mount like an SSH key.
- Pier has **no user accounts**. `PIER_TOKEN` (optional) is a shared secret gate — convenient, not a hard security boundary.
- Pier fetches web pages and favicons from your own containers to read titles/icons. Do not point `pier.url` / custom links at hosts you do not trust.

## Recommended deployment

1. Keep it on a LAN, VPN, or behind fnConnect — **never** port-forward 3390 to the public internet.
2. If you want a gate, set `PIER_TOKEN` and use HTTPS via your reverse proxy.
3. Keep the socket read-only (`:ro`) as shipped in both compose files.

## Reporting a vulnerability

Please use [GitHub private vulnerability reporting](../../security/advisories/new) instead of a public issue.
We aim to respond within 7 days; fixes ship as a patch release with an advisory.