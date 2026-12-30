#Requires -Version 7.0
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/VerifiedArchive.ps1"
Add-Type -AssemblyName System.IO.Compression.FileSystem
$project = Split-Path $PSScriptRoot -Parent
$pin = (Get-Content -LiteralPath "$project/config/dependencies.lock.json" -Raw | ConvertFrom-Json).upstreamAji
$cache = (New-Item -ItemType Directory -Force (Join-Path $project 'build/third-party/libaji')).FullName
$archive = Join-Path $cache ($pin.sha256 + ".zip")
Get-VerifiedArchive -Uri $pin.url -Sha256 $pin.sha256 -Path $archive

# Keep the dispatcher and the CUDA-only backend together. Never mix in aji_trt.
$dest = (New-Item -ItemType Directory -Force (Join-Path $project 'runtime/animejanai/cuda')).FullName

$zip = [IO.Compression.ZipFile]::OpenRead($archive)
try {
    foreach ($name in 'aji.dll', 'aji_cuda.dll') {
        [IO.Compression.ZipFileExtensions]::ExtractToFile($zip.GetEntry($name), (Join-Path $dest $name), $true)
    }
} finally {
    $zip.Dispose()
}
