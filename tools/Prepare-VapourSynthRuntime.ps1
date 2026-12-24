param([string]$RuntimeRoot = 'runtime')

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$build = Join-Path $project 'build'
$root = [IO.Path]::GetFullPath((Join-Path $project $RuntimeRoot))
if ([IO.Path]::IsPathRooted($RuntimeRoot) -or -not $root.StartsWith("$project\", [StringComparison]::OrdinalIgnoreCase)) {
    throw 'RuntimeRoot must be a relative path inside the project.'
}
$dest = Join-Path $root 'vapoursynth'
foreach ($path in $build, $dest) {
    for ($dir = [IO.DirectoryInfo]$path; $dir -and $dir.FullName -ne $project; $dir = $dir.Parent) {
        if ($dir.Exists -and ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Refusing a linked runtime or cache directory: $dir"
        }
    }
}
if ((Test-Path -LiteralPath $dest) -and -not (Test-Path -LiteralPath (Join-Path $dest 'python313._pth') -PathType Leaf)) {
    throw "Refusing to replace an unrecognized directory: $dest"
}
New-Item -ItemType Directory -Force -Path $build | Out-Null

function Get-RuntimeArchive([string]$Url, [string]$Sha256) {
    $archive = Join-Path $build ([IO.Path]::GetFileName($Url))
    if (-not (Test-Path -LiteralPath $archive -PathType Leaf)) {
        Invoke-WebRequest -Uri $Url -OutFile $archive -UseBasicParsing
    }
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $Sha256) {
        throw "Unexpected SHA256 for $archive. Remove it and retry."
    }
    return $archive
}

$python = Get-RuntimeArchive 'https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip' '9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38'
$wheel = Get-RuntimeArchive 'https://files.pythonhosted.org/packages/09/d7/f67e68a7bf35dc24bdff34b30d14baee5b726790c0bed8cba449790dbc33/vapoursynth-82-cp312-abi3-win_amd64.whl' 'dbde9930d4e85de4eb220e05a0314edb7469b9016c5c58a279844b90da4a32b1'

Add-Type -AssemblyName System.IO.Compression.FileSystem
$stage = Join-Path $build "vapoursynth-$([guid]::NewGuid().ToString('N'))"
[IO.Compression.ZipFile]::ExtractToDirectory($python, $stage)
@('python313.zip', '.', 'Lib\site-packages', 'import site') | Set-Content -LiteralPath (Join-Path $stage 'python313._pth') -Encoding ASCII
$vs = (New-Item -ItemType Directory -Force (Join-Path $stage 'Lib/site-packages/vapoursynth')).FullName
$archive = [IO.Compression.ZipFile]::OpenRead($wheel)
try {
    # R78 and later ship the built-in filters in separate CPU-specific DLLs.
    foreach ($name in '__init__.py', '__main__.py', '_cli.py', '_shell.py', '_utils.py', 'libvapoursynth.dll',
            'vsscript.dll', 'vapoursynth.pyd', 'vspipe.exe', 'libvapoursynthfilters.dll',
            'libvapoursynthfilters_avx2.dll', 'libvapoursynthfilters_zn4.dll') {
        [IO.Compression.ZipFileExtensions]::ExtractToFile($archive.GetEntry("vapoursynth/$name"), (Join-Path $vs $name))
    }
    [IO.Compression.ZipFileExtensions]::ExtractToFile($archive.GetEntry('vapoursynth-82.dist-info/licenses/COPYING.LESSER'), (Join-Path $vs 'COPYING.LESSER'))
} finally {
    $archive.Dispose()
}

# Both Python and the DirectShow host must find these DLLs on clean Windows installs.
Copy-Item -LiteralPath (Join-Path $env:SystemRoot 'System32/msvcp140.dll') -Destination $stage
foreach ($dll in 'vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll') {
    Copy-Item -LiteralPath (Join-Path $stage $dll) -Destination $vs
}
& (Join-Path $stage 'python.exe') -B -c "import sys, vapoursynth as vs; assert sys.version_info[:3] == (3,13,17) and str(vs.__version__) == 'R82'; vs.core.std.BlankClip(width=64,height=64).resize.Bicubic(32,32).get_frame(0)"
if ($LASTEXITCODE -ne 0) { throw 'Failed to verify portable Python and VapourSynth.' }

New-Item -ItemType Directory -Force -Path $root | Out-Null
$backup = "$stage-previous"
if (Test-Path -LiteralPath $dest) {
    Move-Item -LiteralPath $dest -Destination $backup
    Write-Host "Previous runtime saved at $backup"
}
try {
    Move-Item -LiteralPath $stage -Destination $dest
} catch {
    if ((Test-Path -LiteralPath $backup) -and -not (Test-Path -LiteralPath $dest)) {
        Move-Item -LiteralPath $backup -Destination $dest
    }
    throw
}
Write-Host "Prepared Python 3.13.17 and VapourSynth R82 at $dest"
