# Cultivate: handoff

For whoever continues this next, a person or an AI session. Written 28 December 2026 for version 2.0.0.

- **Using and installing it, privacy, backups:** `README.md`
- **Shipping an update:** `CLAUDE.md`. Follow every step, because anything pushed to `main` goes live.
- **What changed in each version:** `CHANGELOG.md`

## What it is
A mushroom-growing tracker for iPhone. One web page in plain JavaScript, no server, works offline, everything encrypted on the phone.

| | |
|---|---|
| Live app | https://aleggies.github.io/cultivate/ |
| Hosting | GitHub Pages, `main` branch, `docs/` folder, free |
| The app | `docs/index.html` |
| Offline use and updates | `docs/sw.js` |
| Hashes of shipped files | `docs/version.json`, generated |

**This repo is public because the app is served from it.** On a free GitHub plan, making it private takes the app's address offline and stops updates. It holds code only, never anyone's data.

## Run your own copy
Fork or copy the repo, turn on Pages for `main` and `/docs`, and open your own address. To try it on a computer:

    python3 -m http.server -d docs 8000      # http://localhost:8000

## How the data is protected
- A random key encrypts everything with AES-256-GCM. The passcode, a recovery key and optionally Face ID each unlock that key.
- **If the passcode and the recovery key are both lost, the data is gone.**
- Snapshots stay on the phone. Only an exported backup file survives a lost phone.

## Things to know
- It shares a web address with Shroomstead and Brightside, so it may only touch `cultivate` storage names. A separate address per app would isolate them properly.
- Data changes may only add fields, so that a rollback can still read them. The data format is at version 3.
- `tests/sim.py` needs Python, git and Playwright with Chromium.
