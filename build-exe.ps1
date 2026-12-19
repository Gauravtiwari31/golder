# Builds dist\Golder.exe, a single file that needs no Python. Run install.ps1 once before.
#   powershell -ExecutionPolicy Bypass -File build-exe.ps1
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = '.venv\Scripts\python.exe'
& $python -m pip install --quiet --disable-pip-version-check pyinstaller
if ($LASTEXITCODE) { throw 'Could not install PyInstaller' }
New-Item -ItemType Directory -Force build | Out-Null
Set-Content build\golder.py "from tgvault.shell import main`nmain()"
& $python -m PyInstaller --noconfirm --clean --onefile --windowed --name Golder `
    --icon "$PSScriptRoot\tgvault\ui\icon.ico" --add-data "$PSScriptRoot\tgvault\ui;tgvault\ui" `
    --paths $PSScriptRoot --hidden-import pystray._win32 --log-level WARN `
    --specpath build --workpath build --distpath dist build\golder.py
if ($LASTEXITCODE) { throw 'The build failed' }
Get-FileHash dist\Golder.exe -Algorithm SHA256 | Format-List
