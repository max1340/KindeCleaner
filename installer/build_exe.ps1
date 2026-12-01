# Build standalone KindleCleaner.exe with PyInstaller (--onefile --noconsole)
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RootDir = Split-Path -Parent $ScriptDir
Set-Location $RootDir

$Python = Join-Path $RootDir ".venv\Scripts\python.exe"
$Pytest = Join-Path $RootDir ".venv\Scripts\pytest.exe"
$PyInstaller = Join-Path $RootDir ".venv\Scripts\pyinstaller.exe"

if (-not (Test-Path $Python)) {
    throw "Virtual environment not found at $RootDir\.venv"
}

Write-Host "[1/3] Generating app icon and Windows version info..." -ForegroundColor Cyan
& $Python "assets\generate_icon.py"
if ($LASTEXITCODE -ne 0) { throw "generate_icon.py failed with exit code $LASTEXITCODE" }
& $Python "installer\generate_version_info.py"
if ($LASTEXITCODE -ne 0) { throw "generate_version_info.py failed with exit code $LASTEXITCODE" }

Write-Host "[2/3] Running unit & integration tests..." -ForegroundColor Cyan
& $Pytest -v
if ($LASTEXITCODE -ne 0) { throw "pytest failed with exit code $LASTEXITCODE" }

Write-Host "[3/3] Building dist\KindleCleaner.exe..." -ForegroundColor Cyan
& $PyInstaller --noconfirm --clean "installer\kindle_cleaner.spec"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

$ExePath = Join-Path $RootDir "dist\KindleCleaner.exe"
if (-not (Test-Path $ExePath)) {
    throw "Build failed: $ExePath was not created."
}

$SizeMB = [Math]::Round((Get-Item $ExePath).Length / 1MB, 2)
Write-Host "Build succeeded: $ExePath ($SizeMB MB)" -ForegroundColor Green
