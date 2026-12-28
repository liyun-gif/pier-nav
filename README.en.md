<div align="center">

<img src="static/pier-icon-256.png" width="92" alt="Pier logo" />

# Pier · Docker App Dashboard for fnOS

**Zero-dependency app dashboard that auto-discovers the web services running in your Docker containers — and installs as a native fnOS App Center (FPK) app.**

[简体中文](README.md) · [English](README.en.md) · [Releases](../../releases)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) ![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue) ![no database](https://img.shields.io/badge/no-database-green) ![fnOS App Center](https://img.shields.io/badge/fnOS-FPK-orange)

</div>

![Pier dashboard preview](docs/images/screenshot-desktop.png)

## Why another dashboard?

There are plenty of great homelab dashboards (Heimdall, Homer, Homarr, Flare, Sun-Panel). Pier targets one specific, underserved case: **a NAS running 飞牛 fnOS**, where the dashboard must

1. install like a normal fnOS app (desktop icon, start/stop with the system, reachable through **fnConnect** remote access), and
2. understand how containers are actually run on fnOS — mostly `network_mode: host`, which has *no* Docker port mapping to read.

| | Pier | typical dashboards |
|---|---|---|
| fnOS App Center install (`.fpk`, desktop icon, auto-start) | yes | no |
| Cards stay correct when opened through an fnConnect domain | yes (`lan_host` fallback) | no |
| Auto-discovery of `network_mode: host` containers | yes (image `ExposedPorts` + `PORT`-style env vars) | rarely |
| Multi-port containers (second web port as a chip on the card) | yes | rarely |
| External DB / accounts / telemetry / CDN assets | none | common |
| Favicons | fetched once into a local cache, no third-party icon API | often external |

## Features

- **Auto-discovery with memory.** Polls the Docker API read-only, probes ports for real web responses, grabs `<title>` and favicon. A flaky probe only yellows the status dot — it never removes a card.
- **Native fnOS packaging.** `fnos-fpk/` builds a `.fpk` that registers the desktop icon and lets the App Center own the container lifecycle.
- **fnConnect-aware links.** Card URLs are built from the request `Host`; when Pier is opened through an fnConnect domain it falls back to your LAN address (UI setting, `LAN_HOST`, or auto-detected).
- **Multi-port cards.** Extra web ports become clickable chips (`8091 admin`), deduplicated, with a `+N` menu.
- **Organise without config files.** Drag to reorder, pin, hide, rename, regroup, per-card custom URL, custom links for non-container services, group rename/reorder, collapsible group view, search (`/` to focus).
- **Right-click menu** on any card: open, copy link, edit, move up/down, pin, hide — works for keyboard and touch too.
- **Four glass themes** (2 light, 2 dark), card size 200–400 px, list/grid layout; preferences stored per browser.
- **Config hygiene.** Every save keeps `config.json.bak`; a corrupt config is quarantined as `config.json.corrupt-<ts>` instead of being silently replaced; export/import JSON from the settings panel.
- **Optional access token** (`PIER_TOKEN`) for a lightweight gate.
- Mobile friendly (verified 500–1920 px).

## Gallery

| Dark theme (Ocean) | Group view |
|---|---|
| ![dark](docs/images/screenshot-dark.png) | ![groups](docs/images/screenshot-group-view.png) |
| Grid layout | Right-click menu (move / pin / hide) |
| ![grid](docs/images/screenshot-grid.png) | ![ctx](docs/images/screenshot-ctx.png) |
| Mobile, 500 px | Edit card dialog |
| ![mobile](docs/images/screenshot-mobile.png) | ![edit](docs/images/screenshot-edit.png) |

## Quick start

### fnOS (recommended)

1. Download `pier.nav.fpk` from [Releases](../../releases).
2. fnOS **App Center → install a local package**, or:

   ```bash
   sudo appcenter-cli install-fpk -v 1 /path/to/pier.nav.fpk
   ```

3. Open the new **Pier** desktop icon, or `http://<NAS-IP>:3390`.

The FPK runs a `python:3.12-slim` container on the host network and reads code from `/vol1/1000/pier-nav/` (see `fnos-fpk/README.md` to build your own package).

### Plain Docker / compose

```bash
git clone https://github.com/<you>/pier-nav.git
cd pier-nav
docker compose up -d --build      # host network, port 3390
```

Or pull the prebuilt image from GHCR (multi-arch: `linux/amd64`, `linux/arm64`):

```bash
docker pull ghcr.io/liyun-gif/pier-nav:v2.1.0
docker run -d --name pier-nav --network host \
  -v /var/run/docker.sock:/var/run/docker.sock:ro \
  -v ./data:/data \
  -e PORT=3390 \
  ghcr.io/liyun-gif/pier-nav:v2.1.0
```

Bridge network instead of host? Pier probes services through `PROBE_HOST`, so add
`-e PROBE_HOST=host.docker.internal` and publish the port with `-p 3390:3390`.

Then open `http://<NAS-IP>:3390`. Images are rebuilt automatically on every `v*` tag
(`.github/workflows/release.yml`), and you can also build locally with `docker build -t pier-nav .`.

## Tell Pier how a container should show up (optional)

| Label | Effect |
|---|---|
| `pier.name` | card title |
| `pier.group` | group name |
| `pier.url` | force the target URL (e.g. a reverse-proxy domain) |
| `pier.port` | force the main port — **required for `network_mode: host` containers that expose no hints** |
| `pier.icon` | custom icon URL |
| `pier.desc` | card subtitle |
| `pier.hide=true` | keep the container off the wall |

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `PORT` | `8080` image / `3390` compose | listen port |
| `DATA_DIR` | `/data` | config, icon cache, scan cache |
| `DOCKER_SOCK` | `/var/run/docker.sock` | Docker socket path |
| `DOCKER_API_URL` | – | use a TCP Docker API instead of the socket |
| `PROBE_HOST` | `127.0.0.1` | host used when probing (set to `host.docker.internal` for bridge networks) |
| `SCAN_INTERVAL` | `60` | seconds between scans |
| `LAN_HOST` | – | LAN address used to build card URLs behind fnConnect |
| `PIER_TOKEN` | – | optional access token |
| `FALLBACK_HOST` | `127.0.0.1` | last-resort host for card URLs when the request Host is a domain and LAN detection failed |
| `PIER_BUILD` | baked in | build tag, shown in `/api/healthz` and Settings → About; handy to confirm which build the NAS runs |

## Security

- Pier only sends **GET** requests to the Docker API and never starts, stops, rebuilds or deletes containers.
- **Mounting `docker.sock` is equivalent to root on the host**, even when the client behaves. Keep Pier on a LAN / VPN / fnConnect, never on a bare public port.
- No accounts, no outbound analytics, no third-party assets. `PIER_TOKEN` is a shared-secret gate, not an identity system.
- See [SECURITY.md](SECURITY.md) to report a vulnerability.

## HTTP API

| Endpoint | Purpose |
|---|---|
| `GET /api/healthz` | liveness (`version`, `scanning`, `last_scan`) |
| `GET /api/data` | everything the UI renders |
| `POST /api/refresh` | schedule a background scan; `?wait=1` blocks until done |
| `PUT` / `DELETE` `/api/services/{key}` | override / reset one card |
| `POST` / `DELETE` `/api/custom-links[/{id}]` | custom entries |
| `POST /api/config` | groups, ordering, `lan_host`, default group |
| `GET /api/config/export` · `POST /api/config/import` | portable config |

## Development

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v          # 18 tests, standard library only
uvicorn app.main:app --host 0.0.0.0 --port 3390  # local run (needs a readable Docker daemon)
```

Layout: `app/main.py` (single-file backend on purpose), `static/index.html` (single-file frontend), `tests/test_main.py` (pure-logic tests with built-in FastAPI/httpx stubs), `fnos-fpk/` (fnOS package source).

## Troubleshooting

| Symptom | Fix |
|---|---|
| Cards point at the fnConnect domain | Settings → set the LAN address (or `LAN_HOST`) |
| A `network_mode: host` container is missing | add `pier.port=8096` (or the right port) |
| Container listens on `127.0.0.1` only | make it listen on `0.0.0.0`, or front it with a proxy and set `pier.url` |
| Login page shows no title | still listed — `401/403/407` count as web entry points |
| Nothing appears at all | `curl http://127.0.0.1:3390/api/healthz`; check the socket mount |

## License

[MIT](LICENSE)