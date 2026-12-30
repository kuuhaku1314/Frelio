#Requires -Version 7.0
param([string]$Compiler = 'g++', [string]$CudaSdk = $env:CUDA_PATH,
      [switch]$Direct, [string]$Destination)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/VerifiedArchive.ps1"
$project = Split-Path $PSScriptRoot -Parent
$build = (New-Item -ItemType Directory -Force (Join-Path $project 'build/native/libaji-bridge/0.35.1')).FullName
if (-not $Destination) {
    if ($Direct) { throw 'Choose a separate destination for the paired DirectShow build.' }
    $Destination = Join-Path $project 'data/potplayer'
}
$output = (New-Item -ItemType Directory -Force -Path $Destination).FullName
$vsModule = & python -c 'import vapoursynth; print(vapoursynth.__file__)'
if ($LASTEXITCODE -ne 0) { throw 'The VapourSynth Python package is required.' }
$vsHeaders = Join-Path (Split-Path $vsModule) 'include'
if (-not $CudaSdk -or -not (Test-Path (Join-Path $CudaSdk 'include/cuda.h'))) {
    throw 'Point -CudaSdk or CUDA_PATH at an installed CUDA SDK.'
}
$header = Join-Path $build 'aji.h'
Get-VerifiedArchive -Uri 'https://raw.githubusercontent.com/the-database/animejanai-inference/v0.35.1/include/aji.h' -Sha256 '5C7443218963B34FAA7E06CF4882C76F566E755C8103EC76ECACB50FDF7335CA' -Path $header
$extra = @()
if ($Direct) {
    $extra = @('-DFRELIO_DIRECT', '-I', (Join-Path $project 'native/scheduling'))
}
$target = Join-Path $build $(if ($Direct) { 'direct.dll' } else { 'frelio_libaji.dll' })
& $Compiler -std=c++17 -O3 -Wall -Wextra -shared -static @extra -I $vsHeaders -I (Join-Path $project 'native/nvidia') -I (Join-Path $CudaSdk 'include') -I $build (Join-Path $project 'native/bridge/libaji_bridge.cpp') -o $target
if ($LASTEXITCODE -ne 0) { throw 'Building the VapourSynth plugin failed.' }
Copy-Item -LiteralPath $target -Destination (Join-Path $output 'frelio_libaji.dll')
Get-Item (Join-Path $output 'frelio_libaji.dll')
