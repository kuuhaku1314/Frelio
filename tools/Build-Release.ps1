[CmdletBinding(DefaultParameterSetName='Upstream')]
param(
    [switch]$SkipBuild,
    [string]$VfgWheel,
    [string]$DirectBuild,
    [Parameter(ParameterSetName='Upstream')][switch]$UpstreamAji,
    [Parameter(ParameterSetName='Local')][ValidateNotNullOrEmpty()][string]$LibAjiBuild
)

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$version = (Get-Content -Raw -LiteralPath "$project/desktop/src-tauri/tauri.conf.json" | ConvertFrom-Json).version
$localAji = $PSCmdlet.ParameterSetName -eq 'Local'
$name = "Frelio-$version-Upstream-Windows-x64"
if ($localAji) {
    if (!(Test-Path -LiteralPath "$LibAjiBuild/manifest.json" -PathType Leaf)) {
        throw 'Supply a verified multi-architecture build directory containing manifest.json via -LibAjiBuild.'
    }
    $name = "Frelio-$version-Windows-x64"
}

$native = Join-Path $project 'build/native/frelio-renderer'
$vfgRuntime = 'build/third-party/nvidia-vfg/runtime'
if (-not $SkipBuild -or $VfgWheel) {
    & (Join-Path $project 'tools/Prepare-NvidiaVfgRuntime.ps1') -Wheel $VfgWheel
}
if (-not $SkipBuild) {
    if (!$localAji) { & (Join-Path $project 'tools/Prepare-LibAjiRuntime.ps1') }
    & (Join-Path $project 'tools/Prepare-RifeCppRuntime.ps1')
    & (Join-Path $project 'tools/Build-LibAji.ps1') -Direct -Destination $native
    & (Join-Path $project 'Build.ps1') -StageOnly
    if (!$DirectBuild) {
        $built = & "$PSScriptRoot/perf/direct/Build.ps1" -Queue -Flip -Timing -Precise -Pulse -PrivateRenderer
        $renderer = @($built | Where-Object { $_.Path -like '*\FrelioVideoRenderer64.ax' })
        if ($renderer.Count -ne 1) { throw 'Missing private renderer output.' }
        $DirectBuild = Split-Path $renderer[0].Path -Parent
    }
}
if (!$DirectBuild) {
    throw 'With -SkipBuild, specify -DirectBuild with the matching private DirectShow build directory.'
}
$DirectBuild = (Resolve-Path -LiteralPath $DirectBuild).Path
foreach ($filename in 'FrelioVideoRenderer64.ax','frelio_vapoursynth_filter_64.ax') {
    if (!(Test-Path -LiteralPath "$DirectBuild/$filename" -PathType Leaf)) {
        throw "Missing $filename. Build the paired filters with -PrivateRenderer."
    }
    # A copied upstream renderer would overwrite the user's MPCVR registration.
    # Check the actual COM factories/registration in a temporary, redirected hive.
    & python -I "$PSScriptRoot/perf/direct/verify_registration.py" "$DirectBuild/$filename"
    if ($LASTEXITCODE) { throw "Unexpected DirectShow identity or registration: $filename" }
    $binary = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes("$DirectBuild/$filename"))
    if ($binary -match '(?i)[a-z]:\\[^\x00\r\n]*?\.pdb\x00') { throw "Absolute PDB path in $filename" }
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
    $files = @(
        'README.md', 'LICENSE', 'THIRD_PARTY_NOTICES.md', 'LICENSES/avisynth_filter.txt', 'LICENSES/CC-BY-4.0.txt',
        'LICENSES/vs_temporalfix.txt', 'LICENSES/NVIDIA-NOTICE.txt',
        'animejanai.py', 'desktop_bridge.py', 'engine.py', 'mpv_direct.py', 'policy.py', 'rules.json',
        'assets/performance-rtx5090.json', 'mpv/frelio.lua',
        'docs/GUIDE.md', 'docs/PIPELINE.md', 'docs/BUILD.md', "docs/releases/v$version.md",
        'docs/images/home.png', 'docs/images/pipelines.png', 'docs/images/performance.png',
        'potplayer/config.py', 'potplayer/display.py', 'potplayer/frelio.vpy', 'potplayer/pipeline.py',
        'potplayer/setup.py', 'potplayer/telemetry.py',
        'potplayer/runtime.json', 'potplayer/identity.glsl'
    )
    foreach ($file in $files) { Copy-ReleaseFile $file }
    $pot = Join-Path $payload 'data/potplayer'
    New-Item -ItemType Directory -Force -Path "$pot/external-filter","$pot/renderer" | Out-Null
    Copy-Item -LiteralPath "$native/frelio_libaji.dll" -Destination $pot
    Copy-Item -LiteralPath "$DirectBuild/FrelioVideoRenderer64.ax" -Destination "$pot/renderer"
    Copy-Item -LiteralPath "$DirectBuild/frelio_vapoursynth_filter_64.ax","$DirectBuild/filter/LICENSE.txt" -Destination "$pot/external-filter"
    & "$PSScriptRoot/Pack-DirectSources.ps1" -BuildDir $DirectBuild -Destination $payload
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
    # Stage exactly one matching pair. Never include the SM120-only lab builds.
    $aji = @{ 'aji_cuda.dll' = 'DD3BC141CA57657CB5464CEAE4BFF370A7B92CE4773A96AF3939301085192CAE'
              'aji.dll' = '20B439B2A1181FA5AE60D747C1B90AB356C9883A762DDD42523DB55160D7E078' }
    $lib = Join-Path $project 'runtime/animejanai/cuda'
    if ($localAji) {
        $buildRoot = (Resolve-Path -LiteralPath $LibAjiBuild).Path
        $manifest = Get-Content -Raw -LiteralPath "$buildRoot/manifest.json" | ConvertFrom-Json
        $lib = Join-Path $buildRoot 'build'
        if ($manifest.base -ne '916b7418cb597270e8c296794f75208210c3330e' -or
            $manifest.tree -ne 'b4938b8ad5b4840693d638b9cf3b68c861cb5ea2') {
            throw 'The selected libaji source tree has not been validated.'
        }
        $cache = Get-Content -Raw -LiteralPath "$lib/CMakeCache.txt"
        if ($cache -notmatch '(?m)^AJI_NATIVE_CUDA_ARCHITECTURES:[^=]+=80-real;86-real;89-real;120-real;80-virtual\s*$') {
            throw 'The libaji runtime must include all supported GPU targets.'
        }
        foreach ($dll in @($aji.Keys)) {
            $item = @($manifest.binaries | Where-Object { (Split-Path $_.Path -Leaf) -eq $dll })
            if ($item.Count -ne 1) { throw "Missing manifest entry: $dll" }
            $aji[$dll] = $item[0].Hash
        }
    }
    foreach ($dll in $aji.Keys) {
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
