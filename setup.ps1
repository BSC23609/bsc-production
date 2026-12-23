# BSC Production app - install / update on the SAP server.
# Run in PowerShell as Administrator:
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
# Safe to run again after copying a new version over the folder.
# (Pure ASCII on purpose: Windows PowerShell 5.1 misreads non-ASCII files without a BOM.)

$ErrorActionPreference = "Stop"
$App = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $App
Write-Host "BSC Production app setup in $App" -ForegroundColor Cyan

# 1. Python 3.10+
$py = $null
foreach ($cand in @("py -3", "python")) {
    try {
        $v = & cmd /c "$cand --version" 2>&1
        if ($v -match "Python 3\.(\d+)" -and [int]$Matches[1] -ge 10) { $py = $cand; break }
    } catch {}
}
if (-not $py) {
    Write-Host "Python 3.10 or newer is not installed. Install it from python.org (tick 'Add to PATH'), then run this again." -ForegroundColor Red
    exit 1
}
Write-Host "Using $py ($v)"

# 2. Virtual environment + packages
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    & cmd /c "$py -m venv .venv"
}
& ".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
& ".venv\Scripts\python.exe" -m pip install -r requirements.txt --quiet
if ($LASTEXITCODE -ne 0) { Write-Host "pip install failed" -ForegroundColor Red; exit 1 }

# 3. Folders and config
New-Item -ItemType Directory -Force -Path "data", "logs", "data\attachments" | Out-Null
if (-not (Test-Path "config.ini")) {
    Copy-Item "config.ini.example" "config.ini"
    Write-Host "Created config.ini from the example. Fill in the passwords and settings, then run setup.ps1 again." -ForegroundColor Yellow
    notepad.exe "config.ini"
    exit 0
}

# 4. Create the app tables (does not touch SAP)
& ".venv\Scripts\python.exe" -c "from app.db import init_db; init_db(); print('App database ready')"
if ($LASTEXITCODE -ne 0) { Write-Host "Could not reach the app database in config.ini [appdb]" -ForegroundColor Red; exit 1 }

# 5. Scheduled task: start at boot, restart if it stops, never time out, below-normal priority (SAP and SQL first)
$TaskName = "BSC Production App"
$action = New-ScheduledTaskAction -Execute "$App\start_server.bat" -WorkingDirectory $App
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 7 -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*run.py*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal | Out-Null
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 6

$port = (Select-String -Path "config.ini" -Pattern "^\s*port\s*=\s*(\d+)" | Select-Object -First 1).Matches.Groups[1].Value
if (-not $port) { $port = "8077" }
try {
    $r = Invoke-WebRequest -Uri "http://localhost:$port/login" -UseBasicParsing -TimeoutSec 10
    Write-Host "App is running: http://localhost:$port  (first login admin / admin123 - change it)" -ForegroundColor Green
} catch {
    Write-Host "Task started but the app did not answer yet. Check logs\server.log" -ForegroundColor Yellow
}
