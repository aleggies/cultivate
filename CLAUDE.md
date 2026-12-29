# Instructions for Claude: shipping Cultivate updates

This repo is Alex's mushroom cultivation app, served by GitHub Pages from `docs/` at https://aleggies.github.io/cultivate/.
**Anything pushed to `main` goes live for everyone who installed it** (Alex, and anyone he shares it with). Follow every step.

## Layout
- `docs/` is the published app. `index.html` is the whole app (vanilla JS, no build, iOS-style UI, light/dark). `sw.js` is the service worker (verified install, rollback, touches only `cultivate-*` caches). There are also icons and the manifest.
- `docs/version.json` is GENERATED. Never edit it by hand.
- `tools/release.py` stamps a version and writes the SHA-256 hashes.
- `tests/sim.py` is the full end-to-end simulation (fake repo → Pages-like host next to the real Shroomstead app → iPhone-sized browser). It includes "tap everything", encryption, Face ID, update, rollback and recovery checks.
- `tests/qa.py` holds 30 scenario tests (invalid input, empty states, rapid taps, navigation and Back button, unsaved-change drafts, storage failures, network failures, CSV edge cases, passcode throttling, search, accessibility, 4 device layouts, privacy, cross-feature flows). It uses `tests/harness.py`.

## Hard rules
- **Privacy:** user data is encrypted at rest (AES-GCM, key wrapped by passcode / recovery key / Face ID PRF) and must never be stored or exported in the clear, except the CSV export the user explicitly picks. Never add network calls that send data anywhere. Keep the CSP `connect-src 'self'`.
- **Same origin as Shroomstead and Brightside** (`aleggies.github.io`): only use `cultivate.*` storage keys, the `cultivate` IndexedDB and `cultivate-*` caches. Never touch anything else.
- Apple-like look: grouped inset lists, SF-style type, outline tab icons, follows light/dark.
- **Everything tappable does something**: info, an action, or an edit. The simulation fails on dead controls.

## Release checklist
1. Edit `docs/index.html` (and `sw.js` only if truly needed).
2. Data shape changes must be **additive**. Bump `SCHEMA` and add a `MIGRATIONS[n]` step. A rollback must still read newer data.
3. Do not break: the boot-guard `<script>` (rescue screen), `window.__booted=true` once the lock/welcome screen shows, the `booted` message to the SW, `snapshot('pre-update')` in `applyUpdate`, the IDB mirror, the encrypted vault.
4. Run `python3 tools/release.py X.Y.Z "one-line note shown to users"` (version must increase).
5. Run `python3 tests/sim.py` **and** `python3 tests/qa.py`. **Every check must pass. Do not push otherwise.** Add checks for new features.
6. Push everything changed to `main` in ONE commit (`vX.Y.Z: note`).
7. Tell Alex the version, what changed, and that it installs next time the app locks while online.
