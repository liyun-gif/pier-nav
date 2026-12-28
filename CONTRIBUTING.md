# Contributing

Thanks for taking a look. Small, focused PRs are easiest to merge.

## Dev setup

```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
uvicorn app.main:app --host 0.0.0.0 --port 3390  # needs a readable Docker daemon
```

The tests only use the standard library and ship minimal `fastapi` / `httpx` stubs, so they run even without the dependencies installed.

## Layout and conventions

- `app/main.py` — the whole backend. Please keep it a single module; the project's selling point is "copy one file to the NAS, restart, done".
- `static/index.html` — the whole frontend (inline CSS + JS, no build step, no CDN, no framework). Keep it that way.
- Anything user-visible that needs persistence goes into `config.json` through `sanitize_config()`; add new keys to `DEFAULT_CONFIG` and, if they are plain settings, to `SETTINGS_KEYS`.
- New card behaviour should survive the "memory" rule: a failed probe degrades the status dot, it never removes a card.

## Before opening a PR

1. Bump `APP_BUILD` in `app/main.py` (e.g. `2026.12.28.2`) so deployments are identifiable from `/api/healthz`
2. `python -m py_compile app/main.py`
3. `python -m unittest discover -s tests -v`
4. If you touched the UI, open it against a real Docker host and check 500 px / 1024 px / 1500 px widths and all four themes.
5. Update `README.md` (Chinese, primary) + `README.en.md` (English) for user-visible changes — keep the two in sync, and add a line to `CHANGELOG.md`.

## Scope

We are unlikely to accept: a database, multi-user auth, a plugin system, an icon CDN dependency, or splitting the frontend into a bundler project. Those are deliberate trade-offs, not oversights.