param([switch]$SkipBuild, [string]$VfgWheel)

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$name = 'Frelio-Windows-x64'
$vfgRuntime = 'build/third-party/nvidia-vfg/runtime'
if (-not $SkipBuild -or $VfgWheel) {
    & (Join-Path $project 'tools/Prepare-NvidiaVfgRuntime.ps1') -Wheel $VfgWheel
}
if (-not $SkipBuild) {
    & (Join-Path $project 'tools/Prepare-LibAjiRuntime.ps1')
    & (Join-Path $project 'tools/Build-LibAji.ps1')
    & (Join-Path $project 'tools/Build-PotPlayerFilter.ps1')
    & (Join-Path $project 'Build.ps1') -StageOnly
}

$release = (New-Item -ItemType Directory -Force (Join-Path $project 'build/release')).FullName
$stage = (New-Item -ItemType Directory (Join-Path $release "stage-$([guid]::NewGuid().ToString('N'))")).FullName
$payload = (New-Item -ItemType Directory (Join-Path $stage 'Frelio')).FullName
$archive = Join-Path $release "$name.zip"
$pending = Join-Path $stage "$name.zip"

function Copy-ReleaseFile([string]$source, [string]$relativeTarget = $source) {
    $target = Join-Path $payload $relativeTarget
    New-Item -ItemType Directory -Force (Split-Path $target -Parent) | Out-Null
    Copy-Item -LiteralPath (Join-Path $project $source) -Destination $target
}

try {
    $vsRoot = Join-Path $project 'runtime/vapoursynth'
    $python = Join-Path $vsRoot 'python.exe'
    $vsscript = Join-Path $vsRoot 'Lib/site-packages/vapoursynth/vsscript.dll'
    if (-not (Test-Path -LiteralPath $python) -or -not (Test-Path -LiteralPath $vsscript)) {
        throw 'Prepare the portable runtime with tools/Prepare-VapourSynthRuntime.ps1 before packaging.'
    }
    & $python -B -c "import sys, vapoursynth as vs; assert sys.version_info[:3] == (3,13,17) and str(vs.__version__) == 'R82'; vs.core.std.BlankClip(width=64,height=64).resize.Bicubic(32,32).get_frame(0)"
    if ($LASTEXITCODE -ne 0) { throw 'Refresh the portable runtime with tools/Prepare-VapourSynthRuntime.ps1.' }
    Copy-ReleaseFile 'build/package/Frelio/Frelio.exe' 'Frelio.exe'
    $files = @(
        'README.md', 'LICENSE', 'THIRD_PARTY_NOTICES.md', 'LICENSES/avisynth_filter.txt', 'LICENSES/CC-BY-4.0.txt',
        'LICENSES/vs_temporalfix.txt', 'LICENSES/NVIDIA-NOTICE.txt',
        'animejanai.py', 'desktop_bridge.py', 'engine.py', 'mpv_direct.py', 'policy.py', 'rules.json',
        'assets/performance-rtx5090.json', 'mpv/frelio.lua',
        'docs/PIPELINE.md', 'docs/BUILD.md',
        'docs/images/home.png', 'docs/images/pipelines.png', 'docs/images/performance.png',
        'potplayer/config.py', 'potplayer/display.py', 'potplayer/frelio.vpy', 'potplayer/pipeline.py',
        'potplayer/setup.py', 'potplayer/telemetry.py',
        'potplayer/runtime.json', 'potplayer/identity.glsl',
        'data/potplayer/frelio_libaji.dll',
        'data/potplayer/external-filter/frelio_vapoursynth_filter_64.ax',
        'data/potplayer/external-filter/LICENSE.txt'
    )
    foreach ($file in $files) { Copy-ReleaseFile $file }
    foreach ($folder in 'onnx', 'rife') {
        New-Item -ItemType Directory -Force (Join-Path $payload "userdata/models/$folder") | Out-Null
    }
    $vfgFiles = @(
        'frelio-vfg-color.fatbin', 'libs/NVVideoEffects.dll', 'libs/nvVFXVideoFrameGeneration.dll',
        'libs/NVCVImage.dll', 'libs/cudart64_12.dll', 'libs/nvngxruntime.dll',
        'libs/nvVFXVideoSuperRes.dll', 'libs/nvngx_vsr.dll',
        'licenses/NVIDIA-Open-Model-License-Agreements-24-10-2025.pdf',
        'licenses/NVIDIA-Software-License-Agreement-2025.05.05.pdf',
        'licenses/product-specific-terms-for-nvidia-ai-products-2025.05.05.pdf',
        'licenses/THIRD_PARTY.md', 'licenses/ThirdPartyLicenses_VFX_SDK.txt'
    )
    foreach ($file in $vfgFiles) {
        Copy-ReleaseFile "$vfgRuntime/$file" "runtime/nvidia-vfg/$file"
    }
    $shaderPlugin = 'data/potplayer/libvs_placebo.dll'
    if (Test-Path -LiteralPath (Join-Path $project $shaderPlugin)) { Copy-ReleaseFile $shaderPlugin }

    $catalog = (Get-Content -Raw -LiteralPath (Join-Path $project 'rules.json') -Encoding UTF8 | ConvertFrom-Json).models
    $onnx = (New-Item -ItemType Directory -Force (Join-Path $payload 'runtime/animejanai/onnx')).FullName
    $restoreName = $catalog.restore.deh264.file
    $temporalName = $catalog.temporalfix.s1.file
    $downloads = @{
        $restoreName = @{
            uri = "https://github.com/NevermindNilas/TAS-Models-Host/releases/download/main/$restoreName"
            hash = 'EB53169FEBCE716D732842B5B575B7D2666ED1A9F6A2C088CE6EA1DC2C985D24'
        }
        $temporalName = @{
            uri = "https://raw.githubusercontent.com/the-database/mpv-AnimeJaNai/3.12.6/BuildMpvUpscale2xAnimeJaNai/mpv-upscale-2x_animejanai/animejanai/onnx/$temporalName"
            hash = '90DEED0D4B672C918E112A760107455A9A1689DB22B5B45311B23953AB3DD35F'
        }
    }
    $models = foreach ($kind in 'upscale', 'restore', 'temporalfix') { $catalog.$kind.PSObject.Properties.Value }
    foreach ($model in $models) {
        $file = $model.file
        $source = Join-Path $project "runtime/animejanai/onnx/$file"
        $target = Join-Path $onnx $file
        $asset = $downloads[$file]
        if ($asset -and -not (Test-Path -LiteralPath $source)) {
            Invoke-WebRequest -UseBasicParsing -Uri $asset.uri -OutFile $target
        } else {
            Copy-Item -LiteralPath $source -Destination $target
        }
        if ($asset -and (Get-FileHash -LiteralPath $target).Hash -ne $asset.hash) {
            throw "Unexpected SHA256 for $file."
        }
    }
    $rifeCodes = @($catalog.rife.PSObject.Properties.Value | ForEach-Object { $_.code })
    $modelNames = @'
import sys
sys.path.insert(0, sys.argv[1])
from policy import rife_filename
for code in sys.argv[2:]:
    print(rife_filename(int(code)))
'@
    $rifeNames = & $python -c $modelNames $project @rifeCodes
    if ($LASTEXITCODE -ne 0) { throw 'Could not read the bundled RIFE model list.' }
    foreach ($file in $rifeNames) { Copy-ReleaseFile "runtime/animejanai/rife/$file" }
    foreach ($name in 'aji.dll', 'aji_cuda.dll') {
        Copy-ReleaseFile "runtime/animejanai/cuda/$name"
    }
    # mpv loads the dispatcher directly, without starting VapourSynth in its process.
    foreach ($name in 'msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll') {
        Copy-ReleaseFile "runtime/vapoursynth/$name" "runtime/animejanai/cuda/$name"
    }
    Copy-ReleaseFile 'LICENSES/CUDA.txt'

    Get-ChildItem -LiteralPath $vsRoot -Recurse -File | ForEach-Object {
        if ($_.FullName -notmatch '\\__pycache__\\' -and $_.Extension -ne '.pdb') {
            $rel = $_.FullName.Substring($project.Length + 1).Replace('\', '/')
            Copy-ReleaseFile $rel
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
