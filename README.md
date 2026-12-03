# 🍄 Cultivate

A mushroom cultivation hub that lives on your iPhone and works offline. It covers grain spawn, tubs, agar, substrate batches and recipes, supplies, equipment, harvests, dry stock and lifetime stats, including past grows.

## How it fits together

```
Claude ──push──▶ GitHub (private: aleggies/cultivate)
                     │  every 2 min: fetch → verify SHA-256 of every file → atomic deploy
                     ▼
              Your PC (cultivate_server.py, reachable only on your tailnet, port 8443)
                     │  when the app opens at home: verify every file again → snapshot data → install
                     ▼
              iPhone home-screen app (all data on the phone, works offline)
```

**Your data never leaves your devices.** It lives on the iPhone, with a daily copy on your PC. GitHub only holds the app code.

## One-time setup (≈10 min, on your Windows PC)

1. **Tailscale admin → DNS**: make sure MagicDNS is on and **HTTPS Certificates** are enabled.
2. **Run the installer.** In the folder containing `install-windows.ps1`, open PowerShell and run:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install-windows.ps1
   ```
   It will:
   - install Git and Python with winget if they're missing
   - make a **read-only key**, copy it to your clipboard and open the GitHub page to paste it
   - set up a background task that starts when you sign in (no admin needed)
   - print your iPhone link: `https://<your-pc>.<tailnet>.ts.net:8443/`
3. **On the iPhone** (Tailscale on): open that link in **Safari** → Share → **Add to Home Screen**. Open Cultivate from the icon from then on.

Updates and PC backups happen while the PC is awake. The app works fully offline either way.

## Updates

Ask Claude to change the app. Claude edits it, runs the full simulation and pushes a new version. Your PC checks it and deploys it within ~2 minutes. The next time you open the app at home, it updates itself:
- It snapshots your data and backs it up to your PC first.
- It installs only if **every file's SHA-256 matches**. Partial or corrupt downloads are refused.
- If a new version fails to start, the app **rolls back by itself** after 3 tries. A rescue screen also offers "go back" and "export my data".
- It never interrupts you mid-entry.

## Backups (4 layers)

| Layer | When | Where |
|---|---|---|
| ① Mirror copy | every save | iPhone (separate storage area) |
| ② Snapshots | daily + before every update/restore/import/erase | iPhone |
| ③ PC backup | daily + before updates, when at home | `%USERPROFILE%\Cultivate\data\backups` (30 days of everything + 1/month forever) |
| ④ Backup file | when you tap Export | wherever you save it |

If main storage is wiped or corrupted, the app recovers automatically from ① then ②. You can restore from ②, ③ or ④ in **Settings**.

## PC commands
```powershell
$D="$env:USERPROFILE\Cultivate"
py "$D\cultivate_server.py" --repo "$D\repo" --data "$D\data" --status     # what's deployed, last error
py "$D\cultivate_server.py" --repo "$D\repo" --data "$D\data" --rollback   # serve the previous release
Get-Content "$D\data\server.log" -Tail 30
Start-ScheduledTask Cultivate                                           # (re)start the server
```
Uninstall: `Unregister-ScheduledTask Cultivate -Confirm:$false; tailscale serve --https=8443 off; Remove-Item -Recurse "$env:USERPROFILE\Cultivate"`

Your data is tied to the link. If you ever move the server: Export backup → install from the new link → Restore from file.
