# Publish a new OTA release to GitHub (https://github.com/max1340/KindeCleaner)
param(
    [Parameter(Mandatory = $true)]
    [string]$Version,
    [string]$Notes = "",
    [string]$NotesFile = ""
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RootDir = Split-Path -Parent $ScriptDir
Set-Location $RootDir

$CleanVersion = $Version.Trim().TrimStart("v", "V")
if ($CleanVersion -notmatch '^\d+\.\d+(\.\d+)?$') {
    throw "Version must look like 1.1.0 (got '$Version')."
}

$InitFile = Join-Path $RootDir "kindle_cleaner\__init__.py"
$IssFile = Join-Path $RootDir "installer\setup.iss"

# 1. Update APP_VERSION in kindle_cleaner/__init__.py and installer/setup.iss
$initContent = Get-Content -Path $InitFile -Raw -Encoding UTF8
$initUpdated = [regex]::Replace($initContent, 'APP_VERSION\s*=\s*"[^"]+"', "APP_VERSION = `"$CleanVersion`"")
[System.IO.File]::WriteAllText($InitFile, $initUpdated, [System.Text.UTF8Encoding]::new($false))

if (Test-Path $IssFile) {
    $issContent = Get-Content -Path $IssFile -Raw -Encoding UTF8
    $issUpdated = [regex]::Replace($issContent, '#define MyAppVersion "[^"]+"', "#define MyAppVersion `"$CleanVersion`"")
    [System.IO.File]::WriteAllText($IssFile, $issUpdated, [System.Text.UTF8Encoding]::new($false))
}

# 2. Run all tests and build dist\KindleCleaner.exe
& powershell -ExecutionPolicy Bypass -File (Join-Path $ScriptDir "build_exe.ps1")
if ($LASTEXITCODE -ne 0) { throw "Build failed; aborting release." }

$ExePath = Join-Path $RootDir "dist\KindleCleaner.exe"
$Sha256 = (Get-FileHash -Path $ExePath -Algorithm SHA256).Hash.ToLowerInvariant()

# 3. Compose release notes with SHA256 footer
if ($NotesFile -and (Test-Path $NotesFile)) {
    $ReleaseBody = Get-Content -Path $NotesFile -Raw -Encoding UTF8
} elseif ($Notes) {
    $ReleaseBody = $Notes
} else {
    $ReleaseBody = "Обновление до версии $CleanVersion."
}

$TempNotes = Join-Path ([System.IO.Path]::GetTempPath()) "kc_release_${CleanVersion}.md"
$FullBody = ($ReleaseBody.TrimEnd() + "`n`nSHA256: $Sha256`n")
[System.IO.File]::WriteAllText($TempNotes, $FullBody, [System.Text.UTF8Encoding]::new($false))

try {
    # 4. Commit version bump, tag, and push to GitHub
    git add "kindle_cleaner/__init__.py" "installer/setup.iss"
    $diffCached = git diff --cached --name-only
    if ($diffCached) {
        git commit -m "Release v$CleanVersion"
    }
    git tag -f "v$CleanVersion"
    git push origin main
    git push -f origin "v$CleanVersion"

    # 5. Publish GitHub Release with KindleCleaner.exe (draft -> HTTP/1.1 curl upload -> publish)
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & gh release view "v$CleanVersion" --repo "max1340/KindeCleaner" 2>$null | Out-Null
    $existsCode = $LASTEXITCODE
    $ErrorActionPreference = $prevPref
    if ($existsCode -eq 0) {
        & gh release delete "v$CleanVersion" --repo "max1340/KindeCleaner" -y
        if ($LASTEXITCODE -ne 0) { throw "Failed deleting existing release v$CleanVersion" }
    }

    & gh release create "v$CleanVersion" --draft `
        --repo "max1340/KindeCleaner" `
        --title "Книги для Kindle $CleanVersion" `
        --notes-file $TempNotes
    if ($LASTEXITCODE -ne 0) { throw "gh release create --draft failed with exit code $LASTEXITCODE" }

    $relJson = & gh release view "v$CleanVersion" --repo "max1340/KindeCleaner" --json uploadUrl | ConvertFrom-Json
    $uploadBase = ($relJson.uploadUrl -replace '\{\?name,label\}$', '')
    $token = (& gh auth token).Trim()
    $assetName = [System.IO.Path]::GetFileName($ExePath)

    $curlOut = & curl.exe --http1.1 --fail-with-body --connect-timeout 20 --max-time 600 --speed-limit 1000 --speed-time 60 `
        -X POST "$($uploadBase)?name=$assetName" `
        -H "Authorization: Bearer $token" `
        -H "Accept: application/vnd.github+json" `
        -H "Content-Type: application/octet-stream" `
        --data-binary "@$ExePath"
    if ($LASTEXITCODE -ne 0) { throw "curl upload failed ($LASTEXITCODE): $curlOut" }

    & gh release edit "v$CleanVersion" --repo "max1340/KindeCleaner" --draft=false
    if ($LASTEXITCODE -ne 0) { throw "gh release publish (--draft=false) failed with exit code $LASTEXITCODE" }

    Write-Host "Published release v$CleanVersion (SHA256: $Sha256)" -ForegroundColor Green
} finally {
    if (Test-Path $TempNotes) { Remove-Item $TempNotes -Force -ErrorAction SilentlyContinue }
}
