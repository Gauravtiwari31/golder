# Full drive mode: files of any size, disk cache, background uploads.
# Installs two free tools with winget: WinFsp (the drive driver, asks for admin) and rclone.
#   powershell -ExecutionPolicy Bypass -File setup-drive.ps1
foreach ($id in 'WinFsp.WinFsp', 'Rclone.Rclone') {
    winget list --id $id -e --source winget *> $null
    if ($LASTEXITCODE -eq 0) { Write-Host "$id is already installed"; continue }
    winget install --id $id -e --source winget
    if ($LASTEXITCODE) { Write-Host "$id was not installed" -ForegroundColor Red; exit 1 }
}
Write-Host 'Done. In Golder press "Unmount drive", then "Mount drive".'
