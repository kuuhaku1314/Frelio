#Requires -Version 7.0
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/VerifiedArchive.ps1"
Add-Type -AssemblyName System.IO.Compression.FileSystem
$project = Split-Path $PSScriptRoot -Parent
$pin = (Get-Content -LiteralPath "$project/config/dependencies.lock.json" -Raw | ConvertFrom-Json).rifecpp
$name = [IO.Path]::GetFileNameWithoutExtension($pin.url)
$cache = (New-Item -ItemType Directory -Force (Join-Path $project 'build/third-party/rifecpp')).FullName
$archive = Join-Path $cache "$name.zip"
Get-VerifiedArchive -Uri $pin.url -Sha256 $pin.sha256 -Path $archive

$dest = Join-Path $project 'runtime/rifecpp'
New-Item -ItemType Directory -Force (Join-Path $dest 'models') | Out-Null

$zip = [IO.Compression.ZipFile]::OpenRead($archive)
try {
    foreach ($file in 'rifecpp.dll', 'models/rife-4.25.lite-exits.gguf', 'LICENSE', 'NOTICE') {
        [IO.Compression.ZipFileExtensions]::ExtractToFile($zip.GetEntry("$name/$file"), (Join-Path $dest $file), $true)
    }
} finally {
    $zip.Dispose()
}
