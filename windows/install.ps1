# Muse PC Agent - one-click installer (Windows, PowerShell)
# Run from the repo root:  powershell -ExecutionPolicy Bypass -File windows\install.ps1
# Optional: -TailnetIP 100.x.x.x  (your PC's Tailscale IP; default 127.0.0.1 local-only)
param([string]$TailnetIP = "127.0.0.1", [int]$Port = 8765)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$InstallDir = Join-Path $env:USERPROFILE "muse-agent"
Write-Host "Installing Muse PC Agent to $InstallDir (bind $TailnetIP`:$Port)"

# 1. Copy files
New-Item -ItemType Directory -Force $InstallDir | Out-Null
foreach ($f in @("agent.py","ui.html","front.py","open_ui.py","status_window.py","make_icon.py","icon.png","icon.ico","requirements.txt")) {
    Copy-Item (Join-Path $Root $f) $InstallDir -Force
}
if (-not (Test-Path (Join-Path $InstallDir "ai-accounts.json"))) {
    Copy-Item (Join-Path $Root "ai-accounts.example.json") (Join-Path $InstallDir "ai-accounts.json")
}

# 2. Python deps (user install, no admin needed)
python -m pip install --user -r (Join-Path $InstallDir "requirements.txt")

# 3. Generate a random auth token (never commit this file)
$TokenFile = Join-Path $InstallDir "token.txt"
if (-not (Test-Path $TokenFile)) {
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    [Convert]::ToBase64String($bytes).TrimEnd("=") | Set-Content -NoNewline $TokenFile
    Write-Host "Generated token.txt - copy its contents to your AI agent's client config."
} else { Write-Host "token.txt already exists, keeping it." }

# 4. Persist bind address for the agent + UI launcher
[Environment]::SetEnvironmentVariable("MUSE_AGENT_HOST", $TailnetIP, "User")
[Environment]::SetEnvironmentVariable("MUSE_AGENT_PORT", "$Port", "User")
$env:MUSE_AGENT_HOST = $TailnetIP; $env:MUSE_AGENT_PORT = "$Port"

# 5. Firewall: only allow the Tailscale CGNAT range (100.64.0.0/10).
#    Requires an elevated PowerShell; skipped with a warning otherwise.
if ($TailnetIP -ne "127.0.0.1") {
    try {
        if (-not (Get-NetFirewallRule -DisplayName "Muse Agent $Port tailnet" -ErrorAction SilentlyContinue)) {
            New-NetFirewallRule -DisplayName "Muse Agent $Port tailnet" -Direction Inbound `
                -Protocol TCP -LocalPort $Port -RemoteAddress 100.64.0.0/10 -Action Allow | Out-Null
            Write-Host "Firewall rule added (tailnet range only)."
        }
    } catch { Write-Warning "Could not add firewall rule (run PowerShell as admin to add it): $_" }
}

# 6. Autostart scheduled task (on logon, interactive session so it can see the desktop)
$pythonw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $pythonw) { $pythonw = (Get-Command python).Source }
$action  = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$InstallDir\agent.py`"" -WorkingDirectory $InstallDir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3
Register-ScheduledTask -TaskName "MuseAgent" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName "MuseAgent"
Write-Host "Scheduled task 'MuseAgent' registered and started."

# 7. Desktop shortcut -> chat UI
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Muse Agent.lnk"))
$lnk.TargetPath = $pythonw; $lnk.Arguments = "`"$InstallDir\open_ui.py`""
$lnk.WorkingDirectory = $InstallDir; $lnk.IconLocation = "$InstallDir\icon.ico"
$lnk.Save()
Write-Host "Done. Double-click 'Muse Agent' on your desktop, or open http://$TailnetIP`:$Port/ui"
