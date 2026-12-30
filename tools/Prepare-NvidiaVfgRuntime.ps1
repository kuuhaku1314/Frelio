#Requires -Version 7.0
param(
    [string]$Wheel,
    [string]$CudaSdk = $env:CUDA_PATH
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$project = Split-Path $PSScriptRoot -Parent
$pin = (Get-Content -LiteralPath "$project/config/dependencies.lock.json" -Raw | ConvertFrom-Json).vfx
$cache = Join-Path $project 'build/third-party/nvidia-vfg'
if (-not $Wheel) {
    $Wheel = Join-Path $cache $pin.wheel
}
if (-not (Test-Path -LiteralPath $Wheel -PathType Leaf)) {
    throw "NVIDIA VFX wheel missing at $Wheel. See docs/BUILD.md for the official download."
}
$wheelFile = (Resolve-Path -LiteralPath $Wheel).Path
if ((Get-FileHash -LiteralPath $wheelFile -Algorithm SHA256).Hash -ne $pin.sha256) {
    throw 'Use the official NVIDIA nvidia_vfx-0.2.0.0-cp312-abi3-win_amd64.whl.'
}
if (-not $CudaSdk -or -not (Test-Path -LiteralPath (Join-Path $CudaSdk 'bin/nvcc.exe'))) {
    throw 'Point -CudaSdk or CUDA_PATH at CUDA 12.8 or newer.'
}
if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
    $visualStudio = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (-not $visualStudio) { throw 'Install Visual Studio C++ build tools.' }
    & (Join-Path $visualStudio 'Common7/Tools/Launch-VsDevShell.ps1') -Arch amd64 -SkipAutomaticLocation | Out-Null
}

$output = (New-Item -ItemType Directory -Force (Join-Path $cache 'runtime')).FullName
$kernel = Join-Path $output 'frelio-vfg-color.fatbin'
$architectures = foreach ($sm in '75', '80', '86', '89', '120') {
    "--generate-code=arch=compute_$sm,code=sm_$sm"
}
& (Join-Path $CudaSdk 'bin/nvcc.exe') --fatbin @architectures -o $kernel (Join-Path $project 'native/nvidia/vfg_color.cu')
if ($LASTEXITCODE -ne 0) { throw 'Building the NVIDIA VFG color conversion kernels failed.' }

$archive = [IO.Compression.ZipFile]::OpenRead($wheelFile)
try {
    $libs = @('cudart64_12.dll', 'NVCVImage.dll', 'nvngxruntime.dll', 'nvVFXVideoFrameGeneration.dll',
              'NVVideoEffects.dll', 'nvVFXVideoSuperRes.dll', 'nvngx_vsr.dll')
    $binaryDirectory = (New-Item -ItemType Directory -Force (Join-Path $output 'libs')).FullName
    foreach ($name in $libs) {
        $entry = $archive.GetEntry("nvvfx/libs/$name")
        if (-not $entry) { throw "Missing NVIDIA VFG dependency $name." }
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $binaryDirectory $name), $true)
    }
    $licenses = (New-Item -ItemType Directory -Force (Join-Path $output 'licenses')).FullName
    foreach ($entry in $archive.Entries) {
        if ($entry.FullName -like 'nvidia_vfx-0.2.0.0.dist-info/licenses/packaging/*' -and $entry.Name) {
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $licenses $entry.Name), $true)
        }
    }
} finally {
    $archive.Dispose()
}
Get-Item -LiteralPath $output
