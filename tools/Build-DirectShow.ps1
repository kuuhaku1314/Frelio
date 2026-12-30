#Requires -Version 7.0
# Build from the two independent worktrees. No registration or patching.
[CmdletBinding()]
param(
    [string]$RendererSource,
    [string]$FilterSource,
    [string]$SimpleIni,
    [string]$Destination,
    [switch]$Observer,
    [switch]$Trace,
    [ValidateRange(1,32)][int]$Jobs = 5
)
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$lock = Get-Content -LiteralPath "$project/config/dependencies.lock.json" -Raw | ConvertFrom-Json -AsHashtable
$parent = Split-Path $project -Parent
if (!$RendererSource) { $RendererSource = Join-Path $parent $lock.components.renderer.directory }
if (!$FilterSource) { $FilterSource = Join-Path $parent $lock.components.filter.directory }
if (!$SimpleIni) { $SimpleIni = "$project/build/third-party/simpleini" }
if (!$Destination) {
    $variant = if ($Observer -or $Trace) { 'instrumented' } else { 'directshow' }
    $Destination = "$project/build/native/$variant"
}
if (!(Test-Path -LiteralPath "$env:CUDA_PATH/include/cuda.h")) { throw 'Set CUDA_PATH to CUDA Toolkit 12.9 or later.' }
$vr = (Resolve-Path -LiteralPath $RendererSource).Path
$ax = (Resolve-Path -LiteralPath $FilterSource).Path
foreach ($name in 'renderer','filter') {
    $repo = if ($name -eq 'renderer') { $vr } else { $ax }
    & git -C $repo merge-base --is-ancestor $lock.upstream[$name] HEAD
    if ($LASTEXITCODE) { throw "Invalid $name baseline. Check the worktree and fetch its full history." }
}
$dst = (New-Item -ItemType Directory -Force -Path $Destination).FullName
if (!(Test-Path -LiteralPath $SimpleIni)) {
    & git -c core.autocrlf=false clone -q --no-checkout https://github.com/brofield/simpleini.git $SimpleIni
    if ($LASTEXITCODE) { throw 'SimpleIni clone failed.' }
    & git -C $SimpleIni -c core.autocrlf=false checkout -q --detach $lock.upstream.simpleini
    if ($LASTEXITCODE) { throw 'SimpleIni checkout failed.' }
}
$ini = (Resolve-Path -LiteralPath $SimpleIni).Path
foreach ($key in 'baseclasses','minhook','simpleini') {
    $dir = @{baseclasses="$vr/external/BaseClasses"; minhook="$vr/external/minhook"; simpleini=$ini}[$key]
    $rev = & git -C $dir rev-parse HEAD
    if ($LASTEXITCODE -or $rev -ne $lock.upstream[$key]) { throw "Wrong $key revision. Check the submodules." }
}
if ((Get-FileHash "$ini/SimpleIni.h").Hash -ne $lock.simpleIniSha256) { throw 'SimpleIni source differs from lock.' }
$abi = "$vr/Source/SurfaceAbi.h"
if ((Get-FileHash $abi).Hash -ne (Get-FileHash "$ax/vapoursynth_filter/src/SurfaceAbi.h").Hash -or
    !(Select-String -LiteralPath $abi -SimpleMatch "SurfaceAbiVersion = $($lock.surfaceAbi);" -Quiet)) {
    throw 'The two DirectShow checkouts must use the same GPU contract.'
}
$headers = & python -c 'import vapoursynth, pathlib; print(pathlib.Path(vapoursynth.__file__).parent / "include")'
if ($LASTEXITCODE) { throw 'Install VapourSynth with its development headers.' }
$null = New-Item -ItemType Directory -Force -Path "$ax/dep_simpleini","$ax/dep_vapoursynth"
Copy-Item -LiteralPath "$ini/SimpleIni.h" -Destination "$ax/dep_simpleini"
Get-ChildItem -LiteralPath $headers -Filter '*.h' -File | Copy-Item -Destination "$ax/dep_vapoursynth"
$vswhere = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (!$vs) { throw 'Install MSVC x64, ATL and Windows SDK.' }
& "$vs/Common7/Tools/Launch-VsDevShell.ps1" -Arch amd64 -HostArch amd64 -SkipAutomaticLocation | Out-Null
$oldLink = $env:_LINK_
$mode = "Configuration=Release;Platform=x64;PlatformToolset=v143;RegisterOutput=false"
$axName = if ($Observer) { 'observer.ax' } else { 'frelio_vapoursynth_filter_64.ax' }
$vrName = 'FrelioVideoRenderer64.ax'
try {
    $env:_LINK_ = '/PDBALTPATH:%_PDB%'
    & MSBuild.exe "$ax/vapoursynth_filter/vapoursynth_filter.vcxproj" "-property:SolutionDir=$ax\" "-property:$mode;FilterGitHash=direct;FrelioObserver=$($Observer.IsPresent)" -target:Rebuild "-maxCpuCount:$Jobs" -nologo -verbosity:minimal *> "$dst/filter.log"
    if ($LASTEXITCODE) { throw "Filter build failed. See $dst/filter.log" }
    Copy-Item -LiteralPath "$ax/x64/Release/vapoursynth_filter_64.ax" -Destination "$dst/$axName"
    & MSBuild.exe "$vr/MpcVideoRenderer.sln" "-property:$mode;UseOfMfc=false;FrelioTrace=$($Trace.IsPresent)" -target:Rebuild "-maxCpuCount:$Jobs" -nologo -verbosity:minimal *> "$dst/renderer.log"
    if ($LASTEXITCODE) { throw "Renderer build failed. See $dst/renderer.log" }
    Copy-Item -LiteralPath "$vr/_bin/Filter_x64/$vrName" -Destination "$dst/$vrName"
} finally { $env:_LINK_ = $oldLink }
if (!$Trace -and !$Observer) {
    & "$PSScriptRoot/Pack-DirectSources.ps1" -BuildDir $dst -Destination $dst -RendererSource $vr -FilterSource $ax -SimpleIni $ini -HeaderRoot $headers | Out-Null
}
$hashes = [ordered]@{}
$outputs = @($axName,$vrName)
if (!$Trace -and !$Observer) { $outputs += 'sources/Frelio-DirectShow-sources.zip' }
foreach ($f in $outputs) {
    $hashes[$f] = (Get-FileHash -LiteralPath "$dst/$f").Hash
}
[ordered]@{
    surfaceAbi=$lock.surfaceAbi
    observer=$Observer.IsPresent
    trace=$Trace.IsPresent
    filterBase=$lock.upstream.filter
    rendererBase=$lock.upstream.renderer
    filter=(git -C $ax rev-parse HEAD)
    renderer=(git -C $vr rev-parse HEAD)
    filterModified=[bool](git -C $ax status --porcelain)
    rendererModified=[bool](git -C $vr status --porcelain)
    files=$hashes
} | ConvertTo-Json -Depth 3 | Set-Content "$dst/directshow.json" -Encoding utf8NoBOM
Get-Item "$dst/$axName","$dst/$vrName"
