# Builds MooHa.exe and installs it for the current user, with shortcuts on the desktop and in the Start menu.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$python, $target = "$PSScriptRoot\.venv\Scripts\python.exe", "$env:LOCALAPPDATA\Programs\MooHa"
function Invoke-Python { & $python @args; if ($LASTEXITCODE -ne 0) { throw "Failed: python $args" } }
if (-not (Test-Path $python)) { throw "Could not find .venv. Follow Getting started in README.md first." }
if (Get-Process MooHa -ErrorAction SilentlyContinue) { throw "MooHa is running. Close it and try again." }
Write-Host "Building MooHa.exe, this takes a minute or two..."
Invoke-Python -m pip install --quiet --disable-pip-version-check -e ".[app]"
Invoke-Python -m PyInstaller --noconfirm --clean --log-level ERROR packaging\mooha.spec
# The first time, bring along any agents already created in this folder.
if ((Test-Path agents) -and -not (Test-Path "$env:APPDATA\MooHa\agents")) { Copy-Item -Recurse agents (New-Item -ItemType Directory -Force "$env:APPDATA\MooHa") }
if (Test-Path $target) { Remove-Item -Recurse -Force $target }
Copy-Item -Recurse "dist\MooHa" (New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\Programs")
foreach ($folder in "Desktop", "Programs") {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath($folder) + "\MooHa.lnk")
    $link.TargetPath = "$target\MooHa.exe"
    $link.Save()
}
Write-Host "Done. Search for MooHa in the Start menu, or use the icon on the desktop."
