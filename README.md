# 🍄 Cultivate

A mushroom cultivation tracker for iPhone. It covers grain spawn, tubs, agar, substrate batches and recipes, supplies, equipment, harvests, dry stock and lifetime stats, including past grows. It works offline, and **all your data is encrypted on your phone**.

**Install:** open **https://aleggies.github.io/cultivate/** in Safari → Share → **Add to Home Screen**.
Anyone can install it. Everyone gets their own empty app, and their data stays on their own phone.

## Privacy & encryption
- Everything you enter is encrypted on the iPhone with **AES-256-GCM** before it's saved. That covers the main copy, the mirror copy, every snapshot and every backup file.
- The encryption key is never stored in the clear. It's wrapped by your **passcode** (PBKDF2-SHA256, 600,000 rounds), your **recovery key** and, optionally, **Face ID** (a passkey with the PRF extension).
- No accounts, no server, no analytics. A strict Content-Security-Policy blocks the app from contacting any other site. The only thing it downloads is app updates from this site.
- The app locks when you leave it (after 5 minutes by default; you can change this) and clears your data from memory.
- If you lose both your passcode and your recovery key, the data can't be recovered.

## How updates work
```
Claude ──push──▶ GitHub repo (docs/ folder) ──▶ GitHub Pages ──▶ iPhone
```
1. Claude edits the app, runs the full simulation (`tests/sim.py`) and pushes a new version.
2. GitHub Pages publishes it within a minute or two.
3. When the app is online, it downloads the update in the background and checks **every file's SHA-256**. A half-published, tampered or damaged release is refused.
4. It installs **at the lock screen**, so it never interrupts you. It snapshots your (still encrypted) data first.
5. If a new version fails to start, it **rolls back by itself**. A rescue screen also offers "go back" and "export encrypted backup".

## Handy features
- **Search** (magnifier, or press `/` on a keyboard) finds jars, tubs, recipes, supplies and journal notes.
- **Undo** after deleting something. Deleting a species or recipe that's in use tells you what uses it.
- **Unsaved changes** are never lost silently. Closing a form you typed in asks first, and if the app auto-locks mid-edit it offers to resume after you unlock (the draft is encrypted).
- **Settings → Maintenance:** storage health, **Check & repair data**, and a local error log (no grow data, never sent anywhere).
- Works with VoiceOver and keyboards, respects Reduce Motion, and shows a badge on the app icon for things that need you.

## Backups
| Layer | When | Where |
|---|---|---|
| Mirror copy | every save | a second storage area on the iPhone (encrypted) |
| Snapshots | daily + before every update/restore/import/erase | iPhone (encrypted) |
| Backup file | when you tap Export | iCloud Drive / Files / AirDrop (encrypted) |

If the main copy is ever wiped or damaged, the app recovers automatically from the mirror, then from snapshots. To move to a new phone: Export → on the new phone, open the link → **Restore from a backup file**.

## One-time GitHub setup
Repo **Settings → Pages → Build and deployment → Deploy from a branch → `main` / `/docs`**. The repo must be public for free GitHub Pages. Only the app code is public, never anyone's data.
