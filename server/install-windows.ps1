# Cultivate server installer for your Windows PC.
# Run from the folder this file is in:
#     powershell -ExecutionPolicy Bypass -File .\install-windows.ps1
# Safe to re-run (it updates in place).
# What it touches: %USERPROFILE%\Cultivate, %USERPROFILE%\.ssh\cultivate_deploy(.pub),
# one Task Scheduler task ("Cultivate", runs at sign-in, no admin), and one tailscale serve port (8443).

$ErrorActionPreference = 'Stop'
$RepoUrl   = if ($env:CULTIVATE_REPO_URL) { $env:CULTIVATE_REPO_URL } else { 'git@github.com:aleggies/cultivate.git' }
$Dir       = if ($env:CULTIVATE_DIR) { $env:CULTIVATE_DIR } else { Join-Path $env:USERPROFILE 'Cultivate' }
$Port      = 8420
$HttpsPort = 8443
$Key       = Join-Path $env:USERPROFILE '.ssh\cultivate_deploy'

function Say($m) { Write-Host "`n==> $m" -ForegroundColor Yellow }
function Refresh-Path { $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User') }
function Have($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
# Windows PowerShell 5.1 turns a native program's stderr into a terminating error when redirected; run those calls with 'Continue'.
function Native([scriptblock]$b) { $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'; try { & $b } finally { $ErrorActionPreference = $old } }
function Find-Python { foreach ($c in @('py','python')) { if (Have $c) { $exe = Native { & $c -c "import sys;print(sys.executable)" 2>$null | Select-Object -First 1 }; if ($exe -and (Test-Path $exe.Trim())) { return $exe.Trim() } } }; return $null }

# ---------- prerequisites ----------
Say 'Checking Git, Python and Tailscale'
if (-not (Have git)) {
  Write-Host 'Installing Git...'; winget install -e --id Git.Git --accept-source-agreements --accept-package-agreements; Refresh-Path
  if (-not (Have git)) { throw 'Git installed but not on PATH yet. Close this window, open a new PowerShell, and run the installer again.' }
}
$Py = Find-Python
if (-not $Py) {
  Write-Host 'Installing Python...'; winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements; Refresh-Path
  $Py = Find-Python
  if (-not $Py) { throw 'Python installed but not found yet. Close this window, open a new PowerShell, and run the installer again.' }
}
$PyW = Join-Path (Split-Path $Py) 'pythonw.exe'
if (-not (Test-Path $PyW)) { $PyW = $Py }
$Ts = (Get-Command tailscale -ErrorAction SilentlyContinue).Source
if (-not $Ts) { $Ts = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe' }
if (-not (Test-Path $Ts)) { throw 'Tailscale not found. Install it from tailscale.com and sign in, then run this again.' }
Write-Host "  Git: ok   Python: $Py   Tailscale: ok"

# ---------- read-only deploy key ----------
New-Item -ItemType Directory -Force -Path $Dir, (Join-Path $Dir 'data') | Out-Null
$SshCmd = $null
if ($RepoUrl -like 'git@*') {
  Say 'Setting up a read-only key for the private repo'
  New-Item -ItemType Directory -Force -Path (Split-Path $Key) | Out-Null
  if (-not (Test-Path $Key)) {
    # Start-Process passes the argument string verbatim, so -N "" really means "no passphrase" on every PowerShell version.
    Start-Process -FilePath 'ssh-keygen' -ArgumentList "-q -t ed25519 -N `"`" -C cultivate-deploy@$env:COMPUTERNAME -f `"$Key`"" -NoNewWindow -Wait
    if (-not (Test-Path $Key)) { throw 'Could not create the key (is the Windows OpenSSH client installed?).' }
  }
  $KeyFwd = $Key -replace '\\','/'
  $SshExe = Join-Path $env:WINDIR 'System32\OpenSSH\ssh.exe'
  $SshExe = if (Test-Path $SshExe) { $SshExe -replace '\\','/' } else { 'ssh' }
  $SshCmd = "$SshExe -i `"$KeyFwd`" -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
  $env:GIT_SSH_COMMAND = $SshCmd
  while ($true) {
    Native { git ls-remote $RepoUrl *> $null }
    if ($LASTEXITCODE -eq 0) { break }
    Get-Content "$Key.pub" | Set-Clipboard
    Write-Host ''
    Write-Host '  The key is copied to your clipboard. A GitHub page is opening:' -ForegroundColor Cyan
    Write-Host '    Title: My PC    Key: paste (Ctrl+V)    Leave "Allow write access" UNCHECKED'
    Start-Process 'https://github.com/aleggies/cultivate/settings/keys/new'
    Read-Host '  Press Enter once you''ve clicked "Add key"'
  }
  Write-Host '  GitHub access works'
}

# ---------- code ----------
Say 'Getting the code'
$Repo = Join-Path $Dir 'repo'
if (-not (Test-Path (Join-Path $Repo '.git'))) {
  Native { git clone --quiet $RepoUrl $Repo }; if ($LASTEXITCODE) { throw 'git clone failed' }
  if ($SshCmd) { git -C $Repo config core.sshCommand $SshCmd }
} else {
  Native { git -C $Repo fetch --quiet origin main }; if ($LASTEXITCODE) { throw 'git fetch failed' }
  git -C $Repo reset --quiet --hard origin/main
}
Copy-Item (Join-Path $Repo 'server\cultivate_server.py') (Join-Path $Dir 'cultivate_server.py') -Force
$Server = Join-Path $Dir 'cultivate_server.py'
$Data = Join-Path $Dir 'data'

Say 'Verifying and deploying the latest release'
Native { & $Py $Server --repo $Repo --data $Data --check-once }
if ($LASTEXITCODE) { throw 'Release check failed — see the message above.' }

# ---------- background task ----------
Say 'Installing the background task (starts when you sign in)'
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -like '*cultivate_server.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$action   = New-ScheduledTaskAction -Execute $PyW -Argument "`"$Server`" --repo `"$Repo`" --data `"$Data`" --port $Port" -WorkingDirectory $Dir
$trigger  = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
try {
  Register-ScheduledTask -TaskName 'Cultivate' -Description 'Cultivate server (serves the app + receives backups over Tailscale)' -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
  Start-ScheduledTask -TaskName 'Cultivate'
} catch {
  # Fallback if Task Scheduler refuses without admin: a Startup-folder shortcut does the same job.
  Write-Host '  Task Scheduler not available without admin, using a Startup shortcut instead.'
  $lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Startup')) 'Cultivate.lnk'))
  $lnk.TargetPath = $PyW; $lnk.Arguments = "`"$Server`" --repo `"$Repo`" --data `"$Data`" --port $Port"; $lnk.WorkingDirectory = $Dir; $lnk.WindowStyle = 7; $lnk.Save()
  Start-Process -FilePath $PyW -ArgumentList "`"$Server`" --repo `"$Repo`" --data `"$Data`" --port $Port" -WorkingDirectory $Dir -WindowStyle Hidden
}
$ok = $false
for ($i = 0; $i -lt 30; $i++) { try { Invoke-RestMethod "http://127.0.0.1:$Port/api/status" -TimeoutSec 2 | Out-Null; $ok = $true; break } catch { Start-Sleep 1 } }
if (-not $ok) { throw "Server didn't start. Check $Data\server.log" }
Write-Host '  Server running'

# ---------- tailnet only ----------
Say "Publishing on your tailnet only (HTTPS port $HttpsPort)"
Native { & $Ts serve --bg --https=$HttpsPort "http://127.0.0.1:$Port" }
if ($LASTEXITCODE) { throw 'tailscale serve failed. Make sure HTTPS is enabled in the Tailscale admin (DNS page), or run this window as Administrator.' }
$dns = (((Native { & $Ts status --json }) -join "`n") | ConvertFrom-Json).Self.DNSName.TrimEnd('.')

Say 'Done!'
Write-Host ''
Write-Host "  On your iPhone (Tailscale on), open in Safari:" -ForegroundColor Green
Write-Host ''
Write-Host "      https://$($dns):$HttpsPort/" -ForegroundColor Green
Write-Host ''
Write-Host '  Then Share -> Add to Home Screen.'
Write-Host "  Status:  & `"$Py`" `"$Server`" --repo `"$Repo`" --data `"$Data`" --status"
Write-Host "  Logs:    $Data\server.log"
Write-Host '  Note: updates and PC backups happen while this PC is awake.'
