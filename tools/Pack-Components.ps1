#Requires -Version 7.0
# Package the two reviewed DirectShow binaries together and libaji independently.
# No publishing, no registration, no checkout or build.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$DirectBuild,
    [Parameter(Mandatory)][string]$LibAjiBuild,
    [string]$Destination,
    [switch]$Review
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$project = Split-Path $PSScriptRoot -Parent
if (!$Destination) { $Destination = "$project/build/components/packages" }
$out = (New-Item -ItemType Directory -Force -Path $Destination).FullName
$lock = Get-Content -LiteralPath "$project/config/dependencies.lock.json" -Raw | ConvertFrom-Json -AsHashtable
$inputs = & "$PSScriptRoot/Prepare-Runtime.ps1" -SkipBuild -ComponentsOnly -Review:$Review -DirectBuild $DirectBuild -LibAjiBuild $LibAjiBuild

function Write-Package([string]$Kind, [string]$From, [string[]]$Files) {
    $asset = $lock.packages[$Kind].asset
    if ($Review) { $asset = $asset.Replace('.zip','-Review.zip') }
    $target = Join-Path $out $asset
    $pending = "$target.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        $archive = [IO.Compression.ZipFile]::Open($pending, 'Create')
        try {
            foreach ($file in $Files) {
                $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, "$From/$file", $file)
            }
        } finally { $archive.Dispose() }
        [IO.File]::Move($pending, $target, $true)
    } finally { [IO.File]::Delete($pending) }
    return [ordered]@{ asset=$asset; sha256=(Get-FileHash -LiteralPath $target).Hash }
}
$packages = [ordered]@{
    directshow=Write-Package 'directshow' $inputs.Direct @(
        'directshow.json', 'frelio_vapoursynth_filter_64.ax', 'FrelioVideoRenderer64.ax',
        'sources/Frelio-DirectShow-sources.zip'
    )
    inference=Write-Package 'inference' (Split-Path $inputs.Inference -Parent) @(
        'manifest.json', 'build/aji.dll', 'build/aji_cuda.dll'
    )
}
$index = if ($Review) { "$out/packages-review.json" } else { "$out/packages.json" }
$packages | ConvertTo-Json -Depth 3 | Set-Content $index -Encoding utf8NoBOM
Get-Item $index, "$out/$($packages.directshow.asset)", "$out/$($packages.inference.asset)"
