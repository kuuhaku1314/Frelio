#Requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$BuildDir,
    [Parameter(Mandatory)][string]$RendererSource,
    [Parameter(Mandatory)][string]$FilterSource,
    [Parameter(Mandatory)][string]$SimpleIni,
    [Parameter(Mandatory)][string]$HeaderRoot,
    [Parameter(Mandatory)][string]$Destination
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression
$root = (Resolve-Path -LiteralPath $BuildDir).Path
$project = (Resolve-Path -LiteralPath "$PSScriptRoot/..").Path
$dest = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination)
$zipPath = Join-Path $dest 'sources/Frelio-DirectShow-sources.zip'
$licensePath = Join-Path $dest 'LICENSES/DirectShow'
$utf8 = [Text.UTF8Encoding]::new($false)
$files = [ordered]@{}
$renderer = 'FrelioVideoRenderer64.ax'
$filter = 'frelio_vapoursynth_filter_64.ax'
$lock = Get-Content -LiteralPath "$project/config/dependencies.lock.json" -Raw | ConvertFrom-Json -AsHashtable
$pins = $lock.upstream
$source = @{renderer=$RendererSource; filter=$FilterSource; simpleini=$SimpleIni}
function Get-SourcePath([string]$Name) {
    $dir, $rel = $Name.Split('/',2)
    return Join-Path $source[$dir] $rel
}
function Add-SourceText([string]$Name, [string]$Text) {
    $files.Add($Name, $utf8.GetBytes($Text))
}
function Add-SourceFile([string]$Name, [string]$Path) {
    if (!$Path) { $Path = Get-SourcePath $Name }
    $item = Get-Item -LiteralPath $Path
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Unexpected link in $Name" }
    $bytes = [IO.File]::ReadAllBytes($item.FullName)
    $text = $utf8.GetString($bytes)
    if ($text.Contains([char]0) -or $text -match '(?i)[A-Z]:[\\/]+(?:Users|Documents and Settings)[\\/]' -or
        $text.Replace('\','/').Contains($project.Replace('\','/'))) {
        throw "Unexpected binary or local path in $Name"
    }
    $files.Add($Name, $bytes)
}
function Add-SourceTree([string]$Dir, [string[]]$Patterns) {
    # Collect only files in the component index. Keep generated headers explicit.
    $dirPath = if ($source.ContainsKey($Dir)) { $source[$Dir] } else { Get-SourcePath $Dir }
    $names = & git -C $dirPath ls-files -- $Patterns
    if ($LASTEXITCODE -or !$names) { throw "Cannot enumerate $Dir source" }
    foreach ($name in $names) {
        if ($name -eq 'Source/res/dither32x32float16.bin') { continue }
        if ($name -notmatch '^[A-Za-z0-9_() ./+-]+\.(h|cpp|c|rc2?|def|vcxproj|vcxitems|filters|hlsl|cmd|md|txt)$') {
            throw "Unexpected source entry $Dir/$name"
        }
        Add-SourceFile "$Dir/$name"
    }
}
Add-SourceTree 'renderer' @('Source','Include','Shaders','external/*.vcxproj','external/*.vcxproj.filters')
Add-SourceTree 'renderer/external/BaseClasses' @('*.cpp','*.h','Readme.md')
Add-SourceTree 'renderer/external/minhook' @('src','include','AUTHORS.txt','LICENSE.txt')
Add-SourceTree 'filter' @('filter_common','baseclasses','vapoursynth_filter')
foreach ($file in @(
    'renderer/FRELIO.md','filter/FRELIO.md',
    'renderer/MpcVideoRenderer.sln','renderer/common.props','renderer/platform.props',
    'renderer/LICENSE.txt','renderer/Readme.md','renderer/update_revision.cmd',
    'filter/LICENSE.txt','filter/common.props'
)) {
    if (!$files.Contains($file)) { Add-SourceFile $file }
}
foreach ($header in 'renderer/Source/SurfaceAbi.h','filter/vapoursynth_filter/src/SurfaceAbi.h',
                      'renderer/Source/GpuInput.h','filter/vapoursynth_filter/src/Terminal.h') {
    if (!$files.Contains($header)) { throw "Missing tracked DirectShow header: $header" }
}
Add-SourceFile 'renderer/revision.h' "$RendererSource/revision.h"
Add-SourceFile 'filter/dep_simpleini/SimpleIni.h' "$SimpleIni/SimpleIni.h"
foreach ($header in 'VapourSynth4.h','VSConstants4.h','VSHelper4.h','VSScript4.h') {
    Add-SourceFile "filter/dep_vapoursynth/$header" "$HeaderRoot/$header"
}
# Encode the single original 32x32 FP16 texture as text. No shaders or AX files from _bin.
$tile = 'renderer/Source/res/dither32x32float16.bin'
if ((Get-FileHash -LiteralPath (Get-SourcePath $tile)).Hash -ne '24B5048F1390879D3435072F6E48B62B042FD4787B33BFAC5E6D9BC84EC28E7C') {
    throw 'Unexpected renderer dither resource'
}
Add-SourceText "$tile.base64" ([Convert]::ToBase64String([IO.File]::ReadAllBytes((Get-SourcePath $tile))))
Add-SourceFile 'LICENSES/MPCVR-GPL-3.0.txt' "$RendererSource/LICENSE.txt"
Add-SourceFile 'LICENSES/MinHook-HDE.txt' "$RendererSource/external/minhook/LICENSE.txt"
Add-SourceFile 'LICENSES/AviSynth-Filter-MIT.txt' "$FilterSource/LICENSE.txt"
Add-SourceFile 'LICENSES/SimpleIni-MIT.txt' "$SimpleIni/LICENCE.txt"
Add-SourceFile 'LICENSES/VapourSynth-LGPL-2.1.txt' "$project/LICENSES/VapourSynth-LGPL-2.1.txt"
Add-SourceFile 'LICENSES/Frelio-MIT.txt' "$project/LICENSE"
$terms = [IO.File]::ReadAllText("$project/LICENSE")
$copyright = 'Copyright (c) 2026 Frelio contributors'
if (!$terms.Contains($copyright)) { throw 'Check Frelio MIT license before deriving the dependency notices.' }
Add-SourceText 'LICENSES/Microsoft-Samples-MIT.txt' ($terms.Replace($copyright,'Copyright (c) Microsoft Corporation'))
$utils = @'
Copyright (c) 2020-2025 v0lt, Aleksoid
Copyright (c) 2025-2026 v0lt, Aleksoid
'@
Add-SourceText 'LICENSES/MPCVR-Utilities-MIT.txt' ($terms.Replace($copyright,$utils))
$hashes = foreach ($file in $renderer,$filter) {
    $digest = (Get-FileHash -LiteralPath "$root/$file").Hash
    "$digest  $file"
}
$stamp = (Get-Item -LiteralPath "$root/$renderer").LastWriteTime.ToString('yyyy-MM-dd')
Add-SourceText 'LICENSES/NOTICE.md' @"
# DirectShow source and license notices

Modified by Frelio contributors, $stamp. The matching archive is
sources/Frelio-DirectShow-sources.zip. No warranty is provided.

## $renderer

Modified MPC Video Renderer, distributed under GNU GPL v3. Keep the upstream
copyright notices, license and corresponding source available with this build.
Frelio changes cover DirectShow scheduling, D3D11 delivery and optional CUDA
surface exchange. The archive contains the modified renderer and build inputs.
Upstream https://github.com/Aleksoid1978/VideoRenderer/tree/$($pins.renderer)

- BaseClasses from https://github.com/v0lt/BaseClasses/tree/$($pins.baseclasses) with upstream file notices intact.
- Microsoft DirectShow sample origins https://github.com/microsoft/Windows-classic-samples/blob/main/LICENSE
- MinHook and Hacker Disassembler Engine, BSD notices in MinHook-HDE.txt, https://github.com/TsudaKageyu/minhook/tree/$($pins.minhook)
- MediaTypes and utilities by v0lt and Aleksoid use MIT. SubRenderIntf.h carries a BSD notice. Files from Hendrik Leppkes use GPL v2 or later. See individual source headers.

## $filter

Modified VapourSynth Filter from https://github.com/CrendKing/avisynth_filter/tree/$($pins.filter)
under MIT. Frelio changes include separate filter identity, script setup,
metadata delivery, shutdown handling and the private GPU frame interface.
SimpleIni is MIT, https://github.com/brofield/simpleini/tree/$($pins.simpleini).
VapourSynth API headers use LGPL v2.1 or later, except VSHelper4.h (WTFPL v2).
Retain individual source notices. Frelio's MIT license covers its own
independent code and does not replace the licenses of incorporated components.

## Corresponding binaries (SHA-256)

$($hashes -join [Environment]::NewLine)
"@
$rebuild = @'
# Extract the archive to a short local path. Build with Visual Studio 2022, ATL and CUDA.
$ErrorActionPreference = 'Stop'
if (!(Test-Path -LiteralPath "$env:CUDA_PATH/include/cuda.h")) { throw 'Set CUDA_PATH to CUDA Toolkit 12.9 or later.' }
$vswhere = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (!$vs) { throw 'Install Visual Studio 2022 C++ x64 and ATL.' }
& "$vs/Common7/Tools/Launch-VsDevShell.ps1" -Arch amd64 -HostArch amd64 -SkipAutomaticLocation | Out-Null
$renderer = "$PSScriptRoot/renderer"
$filter = "$PSScriptRoot/filter"
$tile = "$renderer/Source/res/dither32x32float16.bin"
[IO.File]::WriteAllBytes($tile, [Convert]::FromBase64String([IO.File]::ReadAllText("$tile.base64")))
$oldLink = $env:_LINK_
try {
    $env:_LINK_ = '/PDBALTPATH:%_PDB%'
    & MSBuild.exe "$filter/vapoursynth_filter/vapoursynth_filter.vcxproj" "-property:SolutionDir=$filter\" "-property:Configuration=Release;Platform=x64;PlatformToolset=v143;FilterGitHash=direct;RegisterOutput=false" -target:Build -maxCpuCount:3 -nologo -verbosity:minimal
    if ($LASTEXITCODE) { throw 'Filter build failed.' }
    # Keep the original revision.h. A source archive has no Git revision to query.
    & MSBuild.exe "$renderer/MpcVideoRenderer.sln" "-property:Configuration=Release;Platform=x64;PlatformToolset=v143;RegisterOutput=false;UseOfMfc=false;PreBuildEventUseInBuild=false" -target:Build -maxCpuCount:3 -nologo -verbosity:minimal
    if ($LASTEXITCODE) { throw 'Renderer build failed.' }
} finally { $env:_LINK_ = $oldLink }
Copy-Item -LiteralPath "$filter/x64/Release/vapoursynth_filter_64.ax" -Destination "$PSScriptRoot/frelio_vapoursynth_filter_64.ax"
Copy-Item -LiteralPath "$renderer/_bin/Filter_x64/@RENDERER@" -Destination $PSScriptRoot
'@
Add-SourceText 'Rebuild.ps1' ($rebuild.Replace('@RENDERER@',$renderer))
Add-SourceText 'README.md' @'
# Frelio DirectShow sources for Windows x64

See LICENSES/NOTICE.md for changes, licensing and the hashes of the associated binaries.
The two worktrees include Frelio sources, dependency sources and required API headers.
The filter uses SimpleIni as a single header. The raw dither tile is represented as Base64.
No third-party executables are included.

Extract to a short path. Install Visual Studio 2022 C++ x64 (v143), ATL, the Windows SDK
with fxc.exe and CUDA Toolkit 12.9 or later. Set CUDA_PATH and run the following command.

    pwsh -NoProfile -File ./Rebuild.ps1

The script builds both AX files locally without Git, downloads or registration.
SDKs, the NVIDIA driver, VapourSynth runtime, models and player are separate.
Build timestamps and paths can change the hashes of rebuilt binaries.
'@

$null = [IO.Directory]::CreateDirectory((Split-Path -Parent $zipPath))
$null = [IO.Directory]::CreateDirectory($licensePath)
$stream = [IO.File]::Open($zipPath, [IO.FileMode]::Create, [IO.FileAccess]::Write)
try {
    $archive = [IO.Compression.ZipArchive]::new($stream, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($name in $files.Keys) {
            $entry = $archive.CreateEntry($name, [IO.Compression.CompressionLevel]::Optimal)
            $data = $files[$name]
            $writer = $entry.Open()
            try { $writer.Write($data, 0, $data.Length) } finally { $writer.Dispose() }
            if ($name.StartsWith('LICENSES/')) {
                [IO.File]::WriteAllBytes((Join-Path $licensePath (Split-Path -Leaf $name)), $data)
            }
        }
    } finally { $archive.Dispose() }
} finally { $stream.Dispose() }
Get-Item -LiteralPath $zipPath
