# Always work in a fresh private checkout. The user's renderer is never registered or overwritten.
[CmdletBinding()]
param(
    [ValidateSet('Original','Trace','Candidate')][string]$Variant='Candidate',
    [string]$Repository='https://github.com/Aleksoid1978/VideoRenderer.git',
    [switch]$LocalSubmodules,
    [string]$Output="$PSScriptRoot/../../../build/perf-lab/mpcvr"
)
$ErrorActionPreference='Stop'
$commit='1e8c29292a839d50eda86cda89d62365359ba3f3'
$submodules=@{
    'external/BaseClasses'='de6f4a9971efcd4f53b2ef94552914c5af25c638'
    'external/minhook'='c3fcafdc10146beb5919319d0683e44e3c30d537'
}
$vswhere=Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs=& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'MSVC x64 tools for Visual Studio 2022 are required.' }
& (Join-Path $vs 'Common7/Tools/Launch-VsDevShell.ps1') -Arch amd64 -SkipAutomaticLocation | Out-Null
$dir=(New-Item -ItemType Directory -Force -Path $Output).FullName
$dst=Join-Path $dir "$Variant-$([guid]::NewGuid().ToString('N').Substring(0,8))"
$src=Join-Path $dst 'VideoRenderer'
function Invoke-MpcGit {
    & git -c core.autocrlf=false @args
    if ($LASTEXITCODE) { throw "Git exited with $LASTEXITCODE." }
}
if ($LocalSubmodules) { $Repository=(Resolve-Path -LiteralPath $Repository).Path }
Invoke-MpcGit clone --no-checkout -- $Repository $src
Invoke-MpcGit -C $src config core.autocrlf false
Invoke-MpcGit -C $src checkout -b "frelio/$Variant" $commit
if ((Invoke-MpcGit -C $src rev-parse HEAD) -ne $commit) { throw 'Unexpected renderer revision.' }
foreach ($entry in $submodules.GetEnumerator()) {
    $path=$entry.Key
    if ($LocalSubmodules) {
        Invoke-MpcGit -C $src -c protocol.file.allow=always -c "submodule.$path.url=$Repository/$path" submodule update --init -- $path
    } else {
        Invoke-MpcGit -C $src submodule update --init -- $path
    }
    if ((Invoke-MpcGit -C "$src/$path" rev-parse HEAD) -ne $entry.Value) { throw "Unexpected revision of $path." }
}
if ($Variant -ne 'Original') {
    $patch=Join-Path $PSScriptRoot "$Variant.patch"
    Invoke-MpcGit -C $src apply --whitespace=nowarn --check $patch
    Invoke-MpcGit -C $src apply --whitespace=nowarn $patch
}
# The Windows SDK also ships an unrelated IQualityControl GUID. Always put DirectShow first.
$props=Join-Path $PSScriptRoot 'QualityControl.props'
& MSBuild.exe "$src/MpcVideoRenderer.sln" "-property:Configuration=Release;Platform=x64;PlatformToolset=v143;RegisterOutput=false;UseOfMfc=false;ForceImportAfterCppTargets=$props" -target:Build -maxCpuCount:6 -nologo -verbosity:minimal *> "$dst/compile.log"
if ($LASTEXITCODE) { throw "Build failed. See $dst/compile.log" }
$ax=Join-Path $dst 'MpcVideoRenderer64.ax'
Copy-Item -LiteralPath "$src/_bin/Filter_x64/MpcVideoRenderer64.ax" -Destination $ax
$iid=[Guid]'56a868a5-0ad4-11ce-b03a-0020af0ba770'
if (-not [BitConverter]::ToString([IO.File]::ReadAllBytes($ax)).Contains([BitConverter]::ToString($iid.ToByteArray()))) {
    throw 'Missing DirectShow IQualityControl IID'
}
Get-FileHash -LiteralPath $ax | Format-List
