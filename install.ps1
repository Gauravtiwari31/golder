# One-time setup: Python environment, packages, shortcuts. Safe to run again.
#   powershell -ExecutionPolicy Bypass -File install.ps1
param([switch]$NoShortcut, [switch]$NoStart)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$app = Join-Path $PSScriptRoot '.venv\Scripts\golder-app.exe'

if (Get-CimInstance Win32_Process -Filter "Name LIKE 'python%' OR Name LIKE '%-app.exe'" |
        Where-Object { $_.CommandLine -match 'tgvault\.shell|golder-app|tgvault-app' }) {
    throw 'Golder is running. Quit it first (tray icon, Quit), then run this script again.'
}

if (-not (Test-Path '.venv\Scripts\python.exe')) {
    $found = $null
    foreach ($v in '3.12', '3.13', '3.11') {        # cmd: so a broken Python is skipped, not fatal
        cmd /c "py -$v -c pass >nul 2>nul"
        if ($LASTEXITCODE -eq 0) { $found = $v; break }
    }
    if ($found) {
        Write-Host "Creating the environment with Python $found"
        & py "-$found" -m venv .venv
    } elseif (Get-Command uv -ErrorAction SilentlyContinue) {
        Write-Host 'Creating the environment with uv'
        & uv venv --quiet --seed --python 3.12 .venv
    } else {
        throw 'Python 3.12 is missing. Run: winget install Python.Python.3.12   then this script again.'
    }
    if ($LASTEXITCODE) { throw 'Could not create .venv' }
}
Write-Host 'Installing packages, this takes a few minutes the first time'
& .venv\Scripts\python.exe -m pip install --disable-pip-version-check -e '.[fast,app,dev]'
if ($LASTEXITCODE) { throw 'Package installation failed, see the messages above.' }

if (-not $NoShortcut) {
    $shell = New-Object -ComObject WScript.Shell
    foreach ($folder in 'Desktop', 'Programs') {
        $s = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath($folder)) 'Golder.lnk'))
        $s.TargetPath = $app
        $s.WorkingDirectory = $PSScriptRoot
        $s.IconLocation = Join-Path $PSScriptRoot 'tgvault\ui\icon.ico'
        $s.Save()
        Remove-Item (Join-Path ([Environment]::GetFolderPath($folder)) 'tgvault.lnk') -ErrorAction SilentlyContinue   # the app's old name
    }
    Write-Host 'Shortcuts created on the Desktop and in the Start menu'
}
if (-not $NoStart) { Start-Process $app }
Write-Host 'Done'
