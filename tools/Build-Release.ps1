#Requires -Version 7.0
[CmdletBinding()]
param(
    [switch]$SkipBuild,
    [string]$VfgWheel,
    [string]$DirectBuild,
    [switch]$UpstreamAji,
    [string]$LibAjiBuild,
    [string]$Toolkit = $env:CUDA_PATH,
    [switch]$Review
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$project = Split-Path $PSScriptRoot -Parent
$version = (Get-Content -Raw -LiteralPath "$project/desktop/src-tauri/tauri.conf.json" | ConvertFrom-Json).version
$variant = if ($UpstreamAji) { '-Upstream' } else { '' }
if ($Review) { $variant += '-Review' }
$name = "Frelio-$version$variant-Windows-x64"
$components = & "$PSScriptRoot/Prepare-Runtime.ps1" -DirectBuild $DirectBuild -LibAjiBuild $LibAjiBuild -UpstreamAji:$UpstreamAji -SkipBuild:$SkipBuild -Toolkit $Toolkit -Review:$Review
$DirectBuild = $components.Direct
$native = Join-Path $project 'build/native/frelio-renderer'
$vfgRuntime = 'build/third-party/nvidia-vfg/runtime'
if (-not $SkipBuild -or $VfgWheel) {
    & (Join-Path $project 'tools/Prepare-NvidiaVfgRuntime.ps1') -Wheel $VfgWheel
}
if (-not $SkipBuild) {
    & (Join-Path $project 'tools/Build-LibAji.ps1') -Direct -Destination $native
    & (Join-Path $project 'Build.ps1') -StageOnly
}
foreach ($filename in 'FrelioVideoRenderer64.ax','frelio_vapoursynth_filter_64.ax') {
    if (!(Test-Path -LiteralPath "$DirectBuild/$filename" -PathType Leaf)) {
        throw "Missing $filename. Build the matching pair with Build-DirectShow.ps1."
    }
    # A copied upstream renderer would overwrite the user's MPCVR registration.
    # Check the actual COM factories/registration in a temporary, redirected hive.
    & python -I "$project/tests/native/verify_registration.py" "$DirectBuild/$filename"
    if ($LASTEXITCODE) { throw "Unexpected DirectShow identity or registration: $filename" }
}
if ((Get-Item "$project/build/package/Frelio/Frelio.exe").VersionInfo.ProductVersion -ne $version) {
    throw 'Rebuild the desktop executable before packaging.'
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
    & $python -B -c 'import sys, vapoursynth as vs; vs.core.std.LoadPlugin(sys.argv[1]); assert vs.core.frelio_aji.SurfaceVersion()==int(sys.argv[2]); assert hasattr(vs.core.frelio_aji,"Retime")' "$native/frelio_libaji.dll" $components.SurfaceAbi
    if ($LASTEXITCODE) { throw 'Rebuild the matching Frelio bridge before packaging.' }
    $files = @(
        'README.md', 'LICENSE', 'THIRD_PARTY_NOTICES.md', 'LICENSES/avisynth_filter.txt', 'LICENSES/CC-BY-4.0.txt',
        'LICENSES/vs_temporalfix.txt', 'LICENSES/NVIDIA-NOTICE.txt', 'LICENSES/VapourSynth-LGPL-2.1.txt',
        'frelio/__init__.py', 'frelio/animejanai.py', 'frelio/desktop_bridge.py', 'frelio/engine.py',
        'frelio/mpv_direct.py', 'frelio/policy.py', 'config/rules.json', 'config/dependencies.lock.json',
        'assets/performance-rtx5090.json', 'mpv/frelio.lua',
        'docs/GUIDE.md', 'docs/PIPELINE.md', 'docs/BUILD.md', "docs/releases/v$version.md",
        'docs/images/home.png', 'docs/images/pipelines.png', 'docs/images/performance.png',
        'frelio/config.py', 'potplayer/display.py', 'potplayer/frelio.vpy', 'potplayer/pipeline.py',
        'potplayer/setup.py', 'potplayer/telemetry.py',
        'potplayer/runtime.json', 'potplayer/identity.glsl'
    )
    foreach ($file in $files) { Copy-ReleaseFile $file }
    $pot = Join-Path $payload 'data/potplayer'
    New-Item -ItemType Directory -Force -Path "$pot/external-filter","$pot/renderer" | Out-Null
    Copy-Item -LiteralPath "$native/frelio_libaji.dll" -Destination $pot
    Copy-Item -LiteralPath "$DirectBuild/FrelioVideoRenderer64.ax" -Destination "$pot/renderer"
    Copy-Item -LiteralPath "$DirectBuild/frelio_vapoursynth_filter_64.ax" -Destination "$pot/external-filter"
    $sourceZip = "$DirectBuild/sources/Frelio-DirectShow-sources.zip"
    $null = New-Item -ItemType Directory -Force -Path "$payload/sources","$payload/LICENSES/DirectShow"
    Copy-Item -LiteralPath $sourceZip -Destination "$payload/sources"
    $zip = [IO.Compression.ZipFile]::OpenRead($sourceZip)
    try {
        foreach ($entry in $zip.Entries) {
            if ($entry.FullName -match '^LICENSES/[A-Za-z0-9._-]+\.(txt|md)$') {
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, "$payload/LICENSES/DirectShow/$($entry.Name)")
            }
        }
        [IO.Compression.ZipFileExtensions]::ExtractToFile($zip.GetEntry("filter/LICENSE.txt"), "$pot/external-filter/LICENSE.txt")
    } finally { $zip.Dispose() }
    $notice = Get-Content -LiteralPath "$payload/LICENSES/DirectShow/NOTICE.md" -Raw
    foreach ($file in 'frelio_vapoursynth_filter_64.ax','FrelioVideoRenderer64.ax') {
        $digest = (Get-FileHash -LiteralPath "$DirectBuild/$file").Hash
        if (!$notice.Contains("$digest  $file")) { throw "Mismatched sources for $file" }
    }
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

    $catalog = (Get-Content -Raw -LiteralPath (Join-Path $project 'config/rules.json') -Encoding UTF8 | ConvertFrom-Json).models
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
from frelio.policy import rife_filename
for code in sys.argv[2:]:
    print(rife_filename(int(code)))
'@
    $rifeNames = & $python -c $modelNames $project @rifeCodes
    if ($LASTEXITCODE -ne 0) { throw 'Could not read the bundled RIFE model list.' }
    foreach ($file in $rifeNames) { Copy-ReleaseFile "runtime/animejanai/rife/$file" }
    $lib = $components.Inference
    $aji = $components.Hashes
    foreach ($dll in 'aji.dll','aji_cuda.dll') {
        $target = Join-Path $payload "runtime/animejanai/cuda/$dll"
        New-Item -ItemType Directory -Force (Split-Path $target -Parent) | Out-Null
        Copy-Item -LiteralPath "$lib/$dll" -Destination $target
        if ((Get-FileHash -LiteralPath $target).Hash -ne $aji[$dll]) {
            throw "Unexpected libaji build: $dll"
        }
    }
    # mpv loads the dispatcher directly, without starting VapourSynth in its process.
    foreach ($runtimeDll in 'msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll') {
        Copy-ReleaseFile "runtime/vapoursynth/$runtimeDll" "runtime/animejanai/cuda/$runtimeDll"
    }
    Copy-ReleaseFile 'LICENSES/CUDA.txt'
    foreach ($file in 'rifecpp.dll', 'models/rife-4.25.lite-exits.gguf', 'LICENSE', 'NOTICE') {
        Copy-ReleaseFile "runtime/rifecpp/$file"
    }

    Get-ChildItem -LiteralPath $vsRoot -Recurse -File | ForEach-Object {
        if ($_.FullName -notmatch '\\__pycache__\\' -and $_.Extension -ne '.pdb') {
            $rel = $_.FullName.Substring($project.Length + 1).Replace('\', '/')
            Copy-ReleaseFile $rel
        }
    }

    [IO.Compression.ZipFile]::CreateFromDirectory($payload, $pending, [IO.Compression.CompressionLevel]::Optimal, $true)
    Move-Item -LiteralPath $pending -Destination $archive -Force
    Get-Item -LiteralPath $archive
} finally {
    $resolved = (Resolve-Path -LiteralPath $stage).Path
    if ((Split-Path $resolved -Parent) -eq $release -and (Split-Path $resolved -Leaf) -match '^stage-[0-9a-f]{32}$') {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
