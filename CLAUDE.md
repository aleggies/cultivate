# Instructions for Claude: shipping Cultivate updates

This repo is Alex's mushroom cultivation app. His iPhone pulls releases from his Windows PC (over Tailscale), which pulls from `main` here.
**Anything pushed to `main` with a new version reaches Alex's phone automatically.** Follow every step.

## Layout
- `app/` is the shipped files. `index.html` is the whole app (vanilla JS, no build, iOS-style UI, light/dark). `sw.js` is the service worker (verified install, rollback). Icons are stored as `*.png.b64`.
- `app/version.json` is GENERATED. Never edit it by hand.
- `server/cultivate_server.py` runs on the PC (stdlib only). `server/install-windows.ps1` is the installer.
- `tools/release.py` stamps a version and writes the hashes.
- `tests/sim.py` is the full end-to-end simulation (fake GitHub → real server → iPhone-sized browser). It includes a "tap everything" pass.

## Design rules (Alex asked for these)
- Apple-like look: grouped inset lists, SF-style type, outline tab icons, follows light/dark.
- **Everything tappable does something**: info, an action, or an edit. Use `on(fn)` / `row({fn})` / `mt(...)`, and add `INFO` entries for explanations. The simulation fails on dead controls.

## Release checklist
1. Edit `app/index.html` (and `sw.js` only if truly needed).
2. Data shape changes must be **additive**. Bump `SCHEMA` and add a `MIGRATIONS[n]` step. Never delete or rename fields existing data relies on: a rollback must still read newer data.
3. Do not break: the boot-guard `<script>` (rescue screen), `window.__booted=true` after first render, the `booted` message to the SW, `snapshot('pre-update')` in `applyUpdate`, the IDB mirror.
4. Run `python3 tools/release.py X.Y.Z "one-line note shown to Alex"` (version must increase).
5. Run `python3 tests/sim.py`. **Every check must pass. Do not push otherwise.** Add checks for new features.
6. Push everything changed to `main` in ONE commit (`vX.Y.Z: note`).
7. Tell Alex the version, what changed, and that it installs next time he opens the app at home.

## Server changes
The PC runs a copy of `server/cultivate_server.py` and does NOT self-update it, by design. If you change it, tell Alex to re-run `install-windows.ps1`.
