# Run complete test, lint, typecheck, and build verification across the monorepo
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

Write-Host "==> Desktop: Ruff, Mypy, Pytest + Coverage"
Push-Location (Join-Path $Root "desktop")
.\.venv\Scripts\ruff.exe check .
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\mypy.exe config domain infrastructure core modules services native_host app ui main.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m pytest --cov --cov-report=term-missing
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Pop-Location

Write-Host "==> Browser Extension: TypeScript, Vitest, Build"
Push-Location (Join-Path $Root "browser-extension")
npm run typecheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
npm test
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
npm run package
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Pop-Location

Write-Host "All checks passed."
