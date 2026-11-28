param([string]$Toolset = 'v143')

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$sources = (New-Item -ItemType Directory -Force (Join-Path $project 'build/third-party')).FullName
$source = Join-Path $sources 'avisynth-filter'
$filterCommit = 'a07ccda967261832233185f1e1d9979ba12593c0'
$iniCommit = '2b09bcb4fe08e8677b023f31bed1259ee076ee05'

function Get-PinnedSource([string]$Path, [string]$Url, [string]$Commit) {
    if (-not (Test-Path -LiteralPath (Join-Path $Path '.git'))) {
        & git init --quiet $Path
        if ($LASTEXITCODE -ne 0) { throw "Cannot initialize $Path" }
        & git -C $Path fetch --depth 1 $Url $Commit
        if ($LASTEXITCODE -ne 0) { throw "Cannot fetch $Commit" }
        & git -C $Path checkout --quiet --detach FETCH_HEAD
        if ($LASTEXITCODE -ne 0) { throw "Cannot check out $Commit" }
    }
    $head = & git -C $Path rev-parse HEAD
    if ($LASTEXITCODE -ne 0 -or $head -ne $Commit) {
        throw "Expected $Path at $Commit"
    }
}

Get-PinnedSource $source 'https://github.com/CrendKing/avisynth_filter.git' $filterCommit
Get-PinnedSource (Join-Path $source 'dep_simpleini') 'https://github.com/brofield/simpleini.git' $iniCommit
foreach ($name in 'vapoursynth-filter-drain.patch', 'vapoursynth-filter-identity.patch') {
    $patch = Join-Path $project "potplayer/$name"
    & git -C $source apply --reverse --check $patch 2>$null
    if ($LASTEXITCODE -ne 0) {
        & git -C $source apply $patch
        if ($LASTEXITCODE -ne 0) { throw "Cannot apply $name." }
    }
}

$vsModule = & python -c 'import vapoursynth; print(vapoursynth.__file__)'
if ($LASTEXITCODE -ne 0) { throw 'The VapourSynth Python package is required.' }
$vsHeaders = Join-Path (Split-Path $vsModule) 'include'
$dep = (New-Item -ItemType Directory -Force (Join-Path $source 'dep_vapoursynth')).FullName
Get-ChildItem -LiteralPath $vsHeaders -File -Filter '*.h' | Copy-Item -Destination $dep

$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
$visualStudio = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $visualStudio) { throw 'Install Visual Studio C++ build tools with ATL and a Windows SDK.' }
& (Join-Path $visualStudio 'Common7/Tools/Launch-VsDevShell.ps1') -Arch amd64 -SkipAutomaticLocation | Out-Null
& MSBuild.exe (Join-Path $source 'vapoursynth_filter/vapoursynth_filter.vcxproj') "-property:SolutionDir=$source\" "-property:Configuration=Release;Platform=x64;PlatformToolset=$Toolset;FilterGitHash=frelio-drain" -maxCpuCount -nologo
if ($LASTEXITCODE -ne 0) { throw 'Building the external VapourSynth Filter failed.' }

$adapter = (New-Item -ItemType Directory -Force (Join-Path $project 'data/potplayer/external-filter')).FullName
$filter = Join-Path $adapter 'frelio_vapoursynth_filter_64.ax'
Copy-Item -LiteralPath (Join-Path $source 'x64/Release/vapoursynth_filter_64.ax') -Destination $filter
Copy-Item -LiteralPath (Join-Path $source 'LICENSE.txt') -Destination $adapter
Get-Item -LiteralPath $filter
