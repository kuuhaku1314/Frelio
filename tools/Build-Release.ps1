param([switch]$SkipBuild)

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
if (-not $SkipBuild) {
    & (Join-Path $project 'tools/Build-LibAji.ps1')
    & (Join-Path $project 'tools/Build-PotPlayerFilter.ps1')
    & (Join-Path $project 'Build.ps1') -StageOnly
}

$release = (New-Item -ItemType Directory -Force (Join-Path $project 'build/release')).FullName
$stage = (New-Item -ItemType Directory (Join-Path $release "stage-$([guid]::NewGuid().ToString('N'))")).FullName
$payload = (New-Item -ItemType Directory (Join-Path $stage 'Frelio')).FullName
$archive = Join-Path $release 'Frelio-Windows-x64.zip'
$pending = Join-Path $stage 'Frelio-Windows-x64.zip'

function Copy-ReleaseFile([string]$source, [string]$relativeTarget = $source) {
    $target = Join-Path $payload $relativeTarget
    New-Item -ItemType Directory -Force (Split-Path $target -Parent) | Out-Null
    Copy-Item -LiteralPath (Join-Path $project $source) -Destination $target
}

try {
    Copy-ReleaseFile 'build/package/Frelio/Frelio.exe' 'Frelio.exe'
    Copy-Item -LiteralPath (Join-Path $project 'build/package/Frelio/app-libs') -Destination $payload -Recurse
    $files = @(
        'README.md', 'LICENSE', 'THIRD_PARTY_NOTICES.md', 'LICENSES/avisynth_filter.txt',
        'animejanai.py', 'engine.py', 'policy.py', 'rules.json', 'mpv/frelio.lua',
        'docs/PIPELINE.md', 'docs/BUILD.md',
        'potplayer/config.py', 'potplayer/display.py', 'potplayer/frelio.vpy', 'potplayer/pipeline.py',
        'potplayer/runtime.json', 'potplayer/identity.glsl',
        'data/potplayer/frelio_libaji.dll',
        'data/potplayer/external-filter/frelio_vapoursynth_filter_64.ax',
        'data/potplayer/external-filter/LICENSE.txt'
    )
    foreach ($file in $files) { Copy-ReleaseFile $file }
    $shaderPlugin = 'data/potplayer/libvs_placebo.dll'
    if (Test-Path -LiteralPath (Join-Path $project $shaderPlugin)) { Copy-ReleaseFile $shaderPlugin }

    $filters = @{ inference = @('.dll', '.txt'); onnx = @('.onnx'); rife = @('.onnx') }
    foreach ($folder in $filters.Keys) {
        $relative = "runtime/animejanai/$folder"
        Get-ChildItem -LiteralPath (Join-Path $project $relative) -File | ForEach-Object {
            if ($_.Extension -in $filters[$folder]) { Copy-ReleaseFile "$relative/$($_.Name)" }
        }
    }

    # Bundle portable Python 3.13 + VapourSynth R77 runtime when prepared (zero-install PotPlayer support)
    $vsRoot = Join-Path $project 'runtime/vapoursynth'
    if (Test-Path -LiteralPath (Join-Path $vsRoot 'Lib/site-packages/vapoursynth/vsscript.dll')) {
        Get-ChildItem -LiteralPath $vsRoot -Recurse -File | ForEach-Object {
            if ($_.FullName -notmatch '\\__pycache__\\' -and $_.Extension -ne '.pdb') {
                $rel = $_.FullName.Substring($project.Length + 1).Replace('\', '/')
                Copy-ReleaseFile $rel
            }
        }
    }

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::CreateFromDirectory($payload, $pending, [IO.Compression.CompressionLevel]::Optimal, $true)
    Move-Item -LiteralPath $pending -Destination $archive -Force
    Get-Item -LiteralPath $archive
} finally {
    $resolved = (Resolve-Path -LiteralPath $stage).Path
    if ((Split-Path $resolved -Parent) -eq $release -and (Split-Path $resolved -Leaf) -match '^stage-[0-9a-f]{32}$') {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
