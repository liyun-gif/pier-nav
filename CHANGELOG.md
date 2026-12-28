# Changelog

All notable changes to Pier are documented here.

## 2.1.0

### Added
- `lan_host` setting (UI + `LAN_HOST` env) so card links stay correct when Pier is opened through an fnConnect domain.
- Port discovery for `network_mode: host` containers (image `ExposedPorts` + `PORT`-style env vars).
- Config export / import, `config.json.bak` on every save, corrupt-config quarantine (`config.json.corrupt-<ts>`).
- Optional access token gate (`PIER_TOKEN`) with a built-in token page.
- Right-click menu entries: move up / move down (touch + keyboard reordering).
- Reset group order, "about" panel (version / container counts / last scan).
- `tests/test_main.py` (18 cases) plus CI; `POST /api/refresh?wait=1`.

### Fixed
- One broken container parse no longer aborts the whole scan; scan timeout resets `scanning`.
- Manual edits (rename / hide / pin / regroup) apply immediately instead of after the next poll.
- Failed favicon fetches were cached forever; now retried after 1 h.
- Duplicate port chips (same page on 80/403, identical `(path, title)`) and non-web private ports are filtered.
- `401/403/407` plain-text login screens are recognised as web entry points.
- Mobile: filter bar collapsed at narrow widths; card subtitle was clipped by the edit button.
- Cards are real links again (middle-click, Ctrl+click, copy-link work); no nested interactive elements.
- Dark theme: primary button text contrast, muted text contrast, modal focus ring.
- `localStorage` access is wrapped for private-mode / disabled-storage browsers.

## 2.0.1

- fnOS App Center (FPK) packaging, new app icon, group management, drag-to-sort, card size presets.

## 2.0.0

- FastAPI single-file backend with read-only Docker discovery, port probing, icon caching, override config; glassmorphism card wall with 4 themes.