# Build FluxDM Windows Executables, Extension Packages, and Installer
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$Desktop = Join-Path $Root "desktop"
$Extension = Join-Path $Root "browser-extension"
$InstallerDir = Join-Path $Root "installer"

Write-Host "==> 1. Building Browser Extension Packages..."
Push-Location $Extension
npm run typecheck
npm test
npm run package
Pop-Location

Write-Host "==> 2. Building Windows Executables with PyInstaller..."
$PyInstaller = Join-Path $Desktop ".venv\Scripts\pyinstaller.exe"
$Spec = Join-Path $InstallerDir "windows\fluxdm.spec"
$DistPath = Join-Path $InstallerDir "dist"
$WorkPath = Join-Path $InstallerDir "build"

& $PyInstaller --noconfirm --clean --distpath $DistPath --workpath $WorkPath $Spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> 3. Checking for Inno Setup Compiler (ISCC.exe)..."
$IsccCandidates = @(
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe"
)
$Iscc = $IsccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($Iscc) {
    $Iss = Join-Path $InstallerDir "inno_setup\fluxdm_setup.iss"
    & $Iscc $Iss
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Host "Installer generated in $InstallerDir\output"
} else {
    Write-Warning "Inno Setup 6 (ISCC.exe) not found. Portable executable built at $DistPath\FluxDM\FluxDM.exe"
}
