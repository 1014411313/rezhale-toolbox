param(
    [string]$Version = "",
    [string]$GradleHome = "D:\gradle"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$moduleProp = Join-Path $root "dist\HyperOS_XJ_New\module.prop"
if (-not $Version) {
    $Version = (Get-Content $moduleProp | Where-Object { $_ -match '^version=' } | Select-Object -First 1) -replace '^version=', ''
}
$versionCode = (Get-Content $moduleProp | Where-Object { $_ -match '^versionCode=' } | Select-Object -First 1) -replace '^versionCode=', ''
$env:GRADLE_USER_HOME = $GradleHome

& python (Join-Path $root "scripts\doctor.py") --profile build
if ($LASTEXITCODE -ne 0) { throw "Build/signing precheck failed" }

Push-Location (Join-Path $root "ToolboxApp")
try {
    .\gradlew.bat :androidApp:assembleDebug --offline --console=plain
    if ($LASTEXITCODE -ne 0) { throw "Gradle build failed" }
} finally {
    Pop-Location
}

& python (Join-Path $root "scripts\doctor.py") --profile build
if ($LASTEXITCODE -ne 0) { throw "Built APK signature check failed" }

$stage = Join-Path ([System.IO.Path]::GetTempPath()) ("xj-package-" + [guid]::NewGuid().ToString('N'))
$moduleDir = Join-Path $stage "HyperOS_XJ_New"
New-Item -ItemType Directory -Path $stage | Out-Null
Copy-Item -Recurse -Force (Join-Path $root "dist\HyperOS_XJ_New") $moduleDir

$apk = Join-Path $root "ToolboxApp\androidApp\build\outputs\apk\debug\androidApp-debug.apk"
$appDir = Join-Path $moduleDir "app"
New-Item -ItemType Directory -Force -Path $appDir | Out-Null
Copy-Item -Force $apk (Join-Path $appDir "rezhale_toolbox.apk")

$moduleEntries = @('META-INF', 'app', 'backdrop', 'licenses', 'module.prop', 'default_settings.json',
    'customize.sh', 'service.sh', 'post-fs-data.sh', 'uninstall.sh', 'action.sh')
Get-ChildItem -LiteralPath $moduleDir -Force | Where-Object { $_.Name -notin $moduleEntries } | ForEach-Object {
    Remove-Item -LiteralPath $_.FullName -Recurse -Force
}

$engineSrc = Join-Path $root "engine"
$engineFiles = @(
    'boot.sh', 'xjctl.sh', 'xjdaemon.sh',
    'lib/env.sh', 'lib/data.sh', 'lib/rear.sh', 'lib/dtbo.sh', 'lib/diag.sh'
)
foreach ($relative in $engineFiles) {
    $source = Join-Path $engineSrc $relative
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "engine allowlist source missing: $relative" }
    $target = Join-Path $moduleDir (Join-Path 'engine' $relative)
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
    Copy-Item -Force $source $target
}

$k5Src = Join-Path $root "k5"
$k5Dirs = @('assets/baa', 'assets/defaults', 'assets/hyperos', 'assets/profiles', 'assets/thermal', 'bin', 'lib', 'scripts')
foreach ($relative in $k5Dirs) {
    $source = Join-Path $k5Src $relative
    if (-not (Test-Path -LiteralPath $source -PathType Container)) { throw "Core allowlist directory missing: $relative" }
    $target = Join-Path $moduleDir (Join-Path 'core' $relative)
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
    Copy-Item -Recurse -Force $source $target
}
foreach ($name in @('init.sh', 'service.sh', 'stop.sh', 'module.prop', 'config/battery.conf')) {
    $source = Join-Path $k5Src $name
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Core allowlist source missing: $name" }
    $target = Join-Path $moduleDir (Join-Path 'core' $name)
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
    Copy-Item -Force $source $target
}
foreach ($blocked in @('assets/ui', 'assets/dtbo', 'webroot', 'hyperosui', 'source_snapshot')) {
    if (Test-Path -LiteralPath (Join-Path $moduleDir (Join-Path 'core' $blocked))) { throw "Core package contains excluded path: $blocked" }
}

$bash = (Get-Command bash -ErrorAction SilentlyContinue).Source
if (-not $bash) { $bash = "C:\Program Files\Git\bin\bash.exe" }
if (-not (Test-Path $bash)) { throw "bash not found; install Git Bash or pass a working bash" }

$fail = 0
Get-ChildItem $moduleDir -Recurse -Filter *.sh | ForEach-Object {
    & $bash -n $_.FullName 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "SYNTAX FAIL $($_.FullName)"
        $fail = 1
    }
}
if ($fail -ne 0) { throw "syntax check failed" }

$stagedProp = Join-Path $moduleDir "module.prop"
$moduleVersion = (Get-Content $stagedProp | Where-Object { $_ -match '^version=' } | Select-Object -First 1) -replace '^version=', ''
$stagedCode = (Get-Content $stagedProp | Where-Object { $_ -match '^versionCode=' } | Select-Object -First 1) -replace '^versionCode=', ''
if ($moduleVersion -ne $Version -or $stagedCode -ne $versionCode) { throw "module.prop version/versionCode mismatch" }
$apks = @(Get-ChildItem $moduleDir -Recurse -File -Filter *.apk)
if ($apks.Count -ne 1 -or $apks[0].FullName -ne (Join-Path $moduleDir "app\rezhale_toolbox.apk")) {
    throw "APK count or path mismatch"
}
$updateBinary = Join-Path $moduleDir "META-INF\com\google\android\update-binary"
if (-not (Test-Path -LiteralPath $updateBinary)) { throw "update-binary missing" }

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = Join-Path $root "dist\热炸了工具箱_v$Version.zip"
if (Test-Path -LiteralPath $zip) { throw "目标 ZIP 已存在，保留原文件: $zip" }
[System.IO.Compression.ZipFile]::CreateFromDirectory(
    $moduleDir, $zip, [System.IO.Compression.CompressionLevel]::Optimal, $false)

$z = [System.IO.Compression.ZipFile]::Open($zip, 'Update')
$execAttr = -2115174400   # 0x81ED0000 -> 0755
$fileAttr = -2119958528   # 0x81A40000 -> 0644
foreach ($e in $z.Entries) {
    $n = $e.FullName
    $exec = ($n -match '\.sh$') -or ($n -eq 'core/bin/freepps') -or ($n -eq 'META-INF/com/google/android/update-binary')
    if ($exec) { $e.ExternalAttributes = $execAttr } else { $e.ExternalAttributes = $fileAttr }
}
$expected = @(
    Get-ChildItem $moduleDir -Recurse -File | ForEach-Object {
        $_.FullName.Substring($moduleDir.Length + 1).Replace('\', '/')
    } | Sort-Object
)
$entries = @($z.Entries | Where-Object { -not $_.FullName.EndsWith('/') })
$actual = @($entries | ForEach-Object { $_.FullName } | Sort-Object)
if (($actual -join "`n") -ne ($expected -join "`n")) {
    $z.Dispose()
    throw "zip content differs from module tree"
}
if (($actual | Select-Object -Unique).Count -ne $actual.Count) {
    $z.Dispose()
    throw "zip has duplicate entries"
}
foreach ($entry in $entries) {
    if ($entry.FullName.StartsWith('/') -or $entry.FullName.Split('/') -contains '..') {
        $z.Dispose()
        throw "zip contains an unsafe path: $($entry.FullName)"
    }
    $stream = $entry.Open()
    try {
        $stream.CopyTo([System.IO.Stream]::Null)
    } finally {
        $stream.Dispose()
    }
}
$forbidden = @('battery/', 'thermal/', 'profiles/', 'webroot/', 'hyperosui/', 'source_snapshot/', 'core/assets/ui/', 'core/assets/dtbo/', 'k5/')
if (@($actual | Where-Object { $name = $_; $forbidden | Where-Object { $name.StartsWith($_, [System.StringComparison]::Ordinal) } }).Count -gt 0) {
    $z.Dispose()
    throw "zip contains excluded legacy/core paths"
}
$apkEntries = @($actual | Where-Object { $_.ToLowerInvariant().EndsWith('.apk') })
if ($apkEntries.Count -ne 1 -or $apkEntries[0] -ne 'app/rezhale_toolbox.apk') {
    $z.Dispose()
    throw "zip APK count or path mismatch"
}
$entry = $z.GetEntry('META-INF/com/google/android/update-binary')
if (-not $entry -or (($entry.ExternalAttributes -shr 16) -band 0x1ff) -ne 0x1ed) {
    $z.Dispose()
    throw "update-binary mode is not 0755"
}
$z.Dispose()
Remove-Item -LiteralPath $stage -Recurse -Force

Write-Host "OK: $zip"
