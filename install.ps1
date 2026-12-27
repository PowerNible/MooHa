# Builds MooHa.exe and installs it for the current user, with shortcuts on the
# desktop and in the Start menu. Run it again to update.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$python  = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$target  = Join-Path $env:LOCALAPPDATA "Programs\MooHa"
$agents  = Join-Path $env:APPDATA "MooHa\agents"
$exe     = Join-Path $target "MooHa.exe"

if (-not (Test-Path $python)) { throw "Could not find .venv. Follow Getting started in README.md first." }
if (Get-Process MooHa -ErrorAction SilentlyContinue) { throw "MooHa is running. Close it and try again." }

Write-Host "Installing build tools..."
& $python -m pip install --quiet --disable-pip-version-check -e ".[app]"
if ($LASTEXITCODE -ne 0) { throw "pip failed." }

Write-Host "Building MooHa.exe, this takes a minute or two..."
& $python -m PyInstaller --noconfirm --clean --log-level ERROR packaging\MooHa.spec
if ($LASTEXITCODE -ne 0) { throw "The build failed." }

# The first time, bring along the agents already created in this folder.
if (-not (Test-Path $agents)) {
    New-Item -ItemType Directory -Force $agents | Out-Null
    Copy-Item "agents\*.toml" $agents
}

if (Test-Path $target) { Remove-Item -Recurse -Force $target }
New-Item -ItemType Directory -Force $target | Out-Null
Copy-Item -Recurse "dist\MooHa\*" $target

$shell = New-Object -ComObject WScript.Shell
foreach ($folder in "Desktop", "Programs") {
    $link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath($folder)) "MooHa.lnk"))
    $link.TargetPath = $exe
    $link.WorkingDirectory = $target
    $link.Description = "Local AI agents"
    $link.Save()
}

Write-Host "Done. Search for MooHa in the Start menu, or use the icon on the desktop."
