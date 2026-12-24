# Pinned private DirectShow test pair. Never registers a filter or modifies an installed player.
[CmdletBinding()]
param(
    [string]$RendererRepository='https://github.com/Aleksoid1978/VideoRenderer.git',
    [string]$FilterRepository='https://github.com/CrendKing/avisynth_filter.git',
    [string]$IniRepository='https://github.com/brofield/simpleini.git',
    [switch]$LocalSubmodules,
    [switch]$Observer,
    [switch]$Queue,
    [switch]$Flip,
    [switch]$Timing,
    [switch]$Precise,
    [switch]$Pulse,
    [switch]$PrivateRenderer,
    [switch]$PacingTrace,
    [string]$Output="$PSScriptRoot/../../../build/perf-lab/direct",
    [int]$Jobs=3
)
$ErrorActionPreference='Stop'
if ($PacingTrace -and !($Precise -and $Queue -and $Observer)) {throw 'Pacing measurement requires -Precise -Queue -Observer.'}
if ($Precise -and !($Flip -and $Timing)) {throw 'The precise pacing experiment requires -Timing and -Flip.'}
if ($Pulse -and !($Precise -and $Queue)) {throw 'Presentation feedback requires -Queue and -Precise.'}
if ($PrivateRenderer -and !$Pulse) {throw 'The private renderer requires -Queue -Flip -Timing -Precise -Pulse.'}
$project = (Resolve-Path -LiteralPath "$PSScriptRoot/../../..").Path
$root = (New-Item -ItemType Directory -Force -Path $Output).FullName
$dst = (New-Item -ItemType Directory -Path (Join-Path $root "direct-$([guid]::NewGuid().ToString('N').Substring(0,8))")).FullName
Write-Output "Building in $dst"
$ax = "$dst/filter"
$vr = "$dst/renderer"
function Invoke-DirectGit {
    & git -c core.autocrlf=false @args
    if ($LASTEXITCODE) { throw "Git exited with $LASTEXITCODE" }
}
function New-PinnedCheckout([string]$src,[string]$path,[string]$sha) {
    Invoke-DirectGit clone -q -c core.autocrlf=false --no-checkout -- $src $path
    Invoke-DirectGit -C $path checkout -q -b frelio/direct $sha
    if ((Invoke-DirectGit -C $path rev-parse HEAD) -ne $sha) { throw "Revision mismatch for $path" }
}
if (-not (Test-Path -LiteralPath "$env:CUDA_PATH/include/cuda.h")) { throw 'Set CUDA_PATH to CUDA Toolkit 12.9 or later.' }
if ($LocalSubmodules) { $RendererRepository=(Resolve-Path -LiteralPath $RendererRepository).Path }
New-PinnedCheckout $RendererRepository $vr '1e8c29292a839d50eda86cda89d62365359ba3f3'
$deps = @{
    'external/BaseClasses'='de6f4a9971efcd4f53b2ef94552914c5af25c638'
    'external/minhook'='c3fcafdc10146beb5919319d0683e44e3c30d537'
}
foreach ($entry in $deps.GetEnumerator()) {
    $path = $entry.Key
    if ($LocalSubmodules) {
        Invoke-DirectGit -C $vr -c protocol.file.allow=always -c "submodule.$path.url=$RendererRepository/$path" submodule update --init -- $path
    } else {
        Invoke-DirectGit -C $vr submodule update --init -- $path
    }
    if ((Invoke-DirectGit -C "$vr/$path" rev-parse HEAD) -ne $entry.Value) { throw "Revision mismatch for $path" }
}
New-PinnedCheckout $FilterRepository $ax 'a07ccda967261832233185f1e1d9979ba12593c0'
New-PinnedCheckout $IniRepository "$dst/simpleini" '2b09bcb4fe08e8677b023f31bed1259ee076ee05'
Invoke-DirectGit -C $ax apply --whitespace=nowarn "$project/potplayer/frelio-filter.patch"
Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/../mpcvr/Candidate.patch"
# This upstream pair is CRLF. Normalize only our private checkout for the LF patches.
foreach ($file in 'VideoRenderer.cpp','VideoRenderer.h') {
    $path = "$vr/Source/$file"
    [IO.File]::WriteAllText($path, [IO.File]::ReadAllText($path).Replace([string][char]13, ''))
}
Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/mpc.patch"
Invoke-DirectGit -C $ax apply --whitespace=nowarn "$PSScriptRoot/ax.patch"
Invoke-DirectGit -C $ax apply --whitespace=nowarn "$PSScriptRoot/ax-registration.patch"
Invoke-DirectGit -C $ax apply --whitespace=nowarn "$PSScriptRoot/ax-diagnostics.patch"
if ($PrivateRenderer) {
    Invoke-DirectGit -C $ax apply --whitespace=nowarn "$PSScriptRoot/ax-pair.patch"
}
$src = "$ax/vapoursynth_filter/src"
Copy-Item -LiteralPath "$PSScriptRoot/SurfaceAbi.h","$PSScriptRoot/Terminal.h" -Destination $src
Copy-Item -LiteralPath "$PSScriptRoot/SurfaceAbi.h","$PSScriptRoot/GpuInput.h","$PSScriptRoot/GpuUnpack.h" -Destination "$vr/Source"
if ($Queue) {
    # The repository may have been checked out with core.autocrlf=true.
    $gpuHeader = "$vr/Source/GpuInput.h"
    [IO.File]::WriteAllText($gpuHeader, [IO.File]::ReadAllText($gpuHeader).Replace("`r`n", "`n"))
    Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/queue.patch"
}
if ($Flip) {
    Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/flip.patch"
}
if ($Timing) {
    Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/timing.patch"
}
if ($Precise) {
    Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/precise.patch"
    Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/guard.patch"
}
if ($Pulse) {
    Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/pulse.patch"
}
$rendererName = 'MpcVideoRenderer64.ax'
if ($PrivateRenderer) {
    foreach ($file in 'dllmain.cpp','SurfaceAbi.h') {
        $path = "$vr/Source/$file"
        [IO.File]::WriteAllText($path, [IO.File]::ReadAllText($path).Replace("`r`n", "`n"))
    }
    Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/private.patch"
    Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/private-delivery.patch"
    $rendererName = 'FrelioVideoRenderer64.ax'
}
if ($PacingTrace) {
    if ($Pulse) {
        Invoke-DirectGit -C $vr apply --whitespace=nowarn --exclude=Source/DX11VideoProcessor.cpp "$PSScriptRoot/trace-pacing.patch"
        Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/trace-pulse.patch"
    } else {
        Invoke-DirectGit -C $vr apply --whitespace=nowarn "$PSScriptRoot/trace-pacing.patch"
    }
}
$null = New-Item -ItemType Directory -Force -Path "$ax/dep_simpleini","$ax/dep_vapoursynth"
Copy-Item -LiteralPath "$dst/simpleini/SimpleIni.h" -Destination "$ax/dep_simpleini"
$module = & python -c 'import vapoursynth; print(vapoursynth.__file__)'
if ($LASTEXITCODE) { throw 'Install the VapourSynth Python package with its headers.' }
Get-ChildItem -LiteralPath "$(Split-Path $module)/include" -Filter '*.h' -File | Copy-Item -Destination "$ax/dep_vapoursynth"
$vswhere = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'MSVC x64, ATL, and Windows SDK are required.' }
& (Join-Path $vs 'Common7/Tools/Launch-VsDevShell.ps1') -Arch amd64 -SkipAutomaticLocation | Out-Null
function Build-PrivateFilter([string]$name) {
    & MSBuild.exe "$ax/vapoursynth_filter/vapoursynth_filter.vcxproj" "-property:SolutionDir=$ax\" "-property:Configuration=Release;Platform=x64;PlatformToolset=v143;FilterGitHash=direct;RegisterOutput=false" -target:Build "-maxCpuCount:$Jobs" -nologo -verbosity:minimal *> "$dst/$name.log"
    if ($LASTEXITCODE) { throw "Build failed. See $dst/$name.log" }
    Copy-Item -LiteralPath "$ax/x64/Release/vapoursynth_filter_64.ax" -Destination "$dst/$name.ax"
}
$savedLinkOptions = $env:_LINK_
try {
    # Embed just the PDB basename, keeping absolute local paths out of release filters.
    if ($PrivateRenderer) { $env:_LINK_ = ($savedLinkOptions + ' /PDBALTPATH:%_PDB%').Trim() }
    Build-PrivateFilter 'frelio_vapoursynth_filter_64'
    $props = "$PSScriptRoot/../mpcvr/QualityControl.props"
    & MSBuild.exe "$vr/MpcVideoRenderer.sln" "-property:Configuration=Release;Platform=x64;PlatformToolset=v143;RegisterOutput=false;UseOfMfc=false;ForceImportAfterCppTargets=$props" -target:Build "-maxCpuCount:$Jobs" -nologo -verbosity:minimal *> "$dst/renderer.log"
    if ($LASTEXITCODE) { throw "Build failed. See $dst/renderer.log" }
    Copy-Item -LiteralPath "$vr/_bin/Filter_x64/$rendererName" -Destination $dst
    if ($Observer) {
        Invoke-DirectGit -C $ax apply --whitespace=nowarn "$PSScriptRoot/observe.patch"
        Copy-Item -LiteralPath "$PSScriptRoot/../playback/observer.h" -Destination $src
        Build-PrivateFilter 'observer'
    }
} finally {
    if ($PrivateRenderer) { $env:_LINK_ = $savedLinkOptions }
}
Get-ChildItem -LiteralPath $dst -File -Filter '*.ax' | Get-FileHash
