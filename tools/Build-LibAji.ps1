param([string]$Compiler = 'g++', [string]$CudaSdk = $env:CUDA_PATH)

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$build = (New-Item -ItemType Directory -Force (Join-Path $project 'build/native/libaji-bridge')).FullName
$output = (New-Item -ItemType Directory -Force (Join-Path $project 'data/potplayer')).FullName
$vsModule = & python -c 'import vapoursynth; print(vapoursynth.__file__)'
if ($LASTEXITCODE -ne 0) { throw 'The VapourSynth Python package is required.' }
$vsHeaders = Join-Path (Split-Path $vsModule) 'include'
if (-not $CudaSdk -or -not (Test-Path (Join-Path $CudaSdk 'include/cuda.h'))) {
    throw 'Point -CudaSdk or CUDA_PATH at an installed CUDA SDK.'
}
$header = Join-Path $build 'aji.h'
if (-not (Test-Path -LiteralPath $header)) {
    Invoke-WebRequest 'https://raw.githubusercontent.com/the-database/animejanai-inference/v0.33.0/include/aji.h' -OutFile $header
}
if ((Get-FileHash -LiteralPath $header).Hash -ne 'C414351F2B209A7548D5B1011C11DCBB323ECA69B9A6708697DDCD8269706EC8') {
    throw 'The libaji v0.33.0 header does not match the expected SHA256.'
}
$target = Join-Path $build 'frelio_libaji.dll'
& $Compiler -std=c++17 -O3 -Wall -Wextra -shared -static -I $vsHeaders -I (Join-Path $CudaSdk 'include') -I $build (Join-Path $project 'potplayer/libaji_bridge.cpp') -o $target
if ($LASTEXITCODE -ne 0) { throw 'Building the VapourSynth plugin failed.' }
Copy-Item -LiteralPath $target -Destination $output
Get-Item (Join-Path $output 'frelio_libaji.dll')
