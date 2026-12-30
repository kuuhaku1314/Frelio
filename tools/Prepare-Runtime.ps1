#Requires -Version 7.0
# Resolve matching components without changing installed filters. Local builds and
# pinned distribution archives have the same layout and validation path.
[CmdletBinding()]
param(
    [string]$DirectBuild, [string]$LibAjiBuild,
    [switch]$UpstreamAji, [switch]$SkipBuild, [switch]$Review, [switch]$ComponentsOnly,
    [string]$Toolkit = $env:CUDA_PATH,
    [string]$ComponentDir
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/VerifiedArchive.ps1"
Add-Type -AssemblyName System.IO.Compression.FileSystem
$project = Split-Path $PSScriptRoot -Parent
$lock = Get-Content -LiteralPath "$project/config/dependencies.lock.json" -Raw | ConvertFrom-Json -AsHashtable
$parent = Split-Path $project -Parent
if (!$ComponentDir) { $ComponentDir = "$project/build/components" }
if ($LibAjiBuild -and $UpstreamAji) { throw 'Choose -LibAjiBuild or -UpstreamAji.' }

function Expand-LockedPackage([string]$Kind) {
    $pin = $lock.packages[$Kind]
    if (!$pin.sha256 -and !$pin.url) { return }
    if ($pin.sha256 -notmatch '^[a-f0-9]{64}$' -or !$pin.url) { throw "Incomplete lock for $Kind" }
    $cache = (New-Item -ItemType Directory -Force "$ComponentDir/cache").FullName
    $file = "$cache/$($pin.sha256).zip"
    Get-VerifiedArchive -Uri $pin.url -Path $file -Sha256 $pin.sha256 -Offline:$SkipBuild
    $out = "$cache/$Kind-$($pin.sha256)"
    if (!(Test-Path -LiteralPath $out)) {
        $temp = "$out-$([guid]::NewGuid().ToString('N'))"
        [IO.Compression.ZipFile]::ExtractToDirectory($file,$temp)
        [IO.Directory]::Move($temp,$out)
    }
    # Bind the extracted manifest to the pinned archive even on a cache hit.
    $name = if ($Kind -eq 'directshow') { 'directshow.json' } else { 'manifest.json' }
    $zip = [IO.Compression.ZipFile]::OpenRead($file)
    try {
        $entry = $zip.GetEntry($name)
        if (!$entry) { throw "Missing $name in $file" }
        $stream = $entry.Open()
        try { Assert-ComponentFile $out $name (Get-FileHash -InputStream $stream).Hash }
        finally { $stream.Dispose() }
    } finally { $zip.Dispose() }
    return $out
}
function Assert-ComponentFile([string]$Root,[string]$Name,[string]$Hash) {
    if ($Hash -notmatch '^[a-f0-9]{64}$' -or (Get-FileHash -LiteralPath "$Root/$Name").Hash -ne $Hash) {
        throw "Component does not match manifest: $Name"
    }
}

function Assert-ComponentRevision([string]$Name, $Revision, $Base, $Modified) {
    if ($Revision -isnot [string] -or $Revision -notmatch '^[a-f0-9]{40}$' -or $Base -isnot [string] -or
        $Base -ne $lock.upstream[$Name] -or $Modified -isnot [bool]) {
        throw "Missing or incompatible build provenance for $Name. Rebuild the component."
    }
    if (!$Review -and $Modified) { throw "Uncommitted $Name build. Use -Review for a local test package." }
    $expected = $lock.components[$Name].commit
    if (!$Review -and $expected -and $Revision -ne $expected) { throw "Unexpected $Name commit: $Revision" }
}
function Assert-ProductionFilter([string]$Path) {
    # Search bytes at any alignment. MSVC stores wide literals in UTF-16LE.
    $image = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($Path))
    if ($image -match '(?i)[a-z]:\\[^\x00\r\n]*?\.pdb\x00') { throw "Absolute PDB path in $Path" }
    foreach ($marker in 'BENCH delivery','BENCH render','.pace','FrelioPacing') {
        if ($image.Contains($marker) -or $image.Contains(($marker.ToCharArray() -join [char]0))) {
            throw "Instrumented binary: $Path ($marker)"
        }
    }
}

if (!$SkipBuild -and !$ComponentsOnly) {
    & "$PSScriptRoot/Prepare-RifeCppRuntime.ps1"
    if ($UpstreamAji) { & "$PSScriptRoot/Prepare-LibAjiRuntime.ps1" }
}
if (!$ComponentsOnly) {
    foreach ($file in $lock.rifecpp.files.Keys) {
        Assert-ComponentFile "$project/runtime/rifecpp" $file $lock.rifecpp.files[$file]
    }
}
if (!$DirectBuild) { $DirectBuild = Expand-LockedPackage 'directshow' }
if (!$DirectBuild) {
    $DirectBuild = "$ComponentDir/directshow"
    if (!$SkipBuild) {
        & pwsh -NoProfile -File "$PSScriptRoot/Build-DirectShow.ps1" -Destination $DirectBuild | Out-Host
        if ($LASTEXITCODE) { throw 'DirectShow component build failed.' }
    }
}
$DirectBuild = (Resolve-Path -LiteralPath $DirectBuild).Path
$pair = Get-Content -LiteralPath "$DirectBuild/directshow.json" -Raw | ConvertFrom-Json -AsHashtable
if ($pair.surfaceAbi -isnot [long] -or $pair.surfaceAbi -ne $lock.surfaceAbi -or $pair.trace -isnot [bool] -or $pair.trace -or
    $pair.observer -isnot [bool] -or $pair.observer) {
    throw 'DirectShow ABI mismatch or instrumented test components.'
}
Assert-ComponentRevision 'filter' $pair.filter $pair.filterBase $pair.filterModified
Assert-ComponentRevision 'renderer' $pair.renderer $pair.rendererBase $pair.rendererModified
foreach ($file in 'frelio_vapoursynth_filter_64.ax','FrelioVideoRenderer64.ax','sources/Frelio-DirectShow-sources.zip') {
    Assert-ComponentFile $DirectBuild $file $pair.files[$file]
    if ($file.EndsWith('.ax')) { Assert-ProductionFilter "$DirectBuild/$file" }
}
if ($UpstreamAji) {
    $lib = "$project/runtime/animejanai/cuda"
    $hashes = $lock.upstreamAji.binaries
} else {
    if (!$LibAjiBuild) { $LibAjiBuild = Expand-LockedPackage 'inference' }
    if (!$LibAjiBuild) {
        $LibAjiBuild = "$ComponentDir/inference"
        if (!$SkipBuild) {
            $src = Join-Path $parent $lock.components.inference.directory
            & pwsh -NoProfile -File "$src/Build-Frelio.ps1" -Toolkit $Toolkit -Destination $LibAjiBuild | Out-Host
            if ($LASTEXITCODE) { throw 'libaji component build failed.' }
        }
    }
    $LibAjiBuild = (Resolve-Path -LiteralPath $LibAjiBuild).Path
    $manifest = Get-Content -LiteralPath "$LibAjiBuild/manifest.json" -Raw | ConvertFrom-Json -AsHashtable
    if ($manifest.component -ne 'animejanai-inference' -or $manifest.architectures -ne $lock.ajiArchitectures) {
        throw 'Use the matching multi-architecture CUDA build.'
    }
    Assert-ComponentRevision 'inference' $manifest.commit $manifest.upstream $manifest.modified
    $lib = "$LibAjiBuild/build"
    $hashes = $manifest.binaries
}
foreach ($dll in 'aji.dll','aji_cuda.dll') { Assert-ComponentFile $lib $dll $hashes[$dll] }
[pscustomobject]@{Direct=$DirectBuild; Inference=$lib; Hashes=$hashes; SurfaceAbi=$lock.surfaceAbi}
