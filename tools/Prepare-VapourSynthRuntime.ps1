param(
    [string]$PythonVersion = '3.13.12'
)

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$dest = Join-Path $project 'runtime/vapoursynth'
$cacheZip = Join-Path $project "build/python-$PythonVersion-embed-amd64.zip"

New-Item -ItemType Directory -Force -Path (Split-Path $cacheZip), $dest | Out-Null

if (-not (Test-Path -LiteralPath $cacheZip)) {
    $url = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
    Write-Host "Downloading $url ..."
    Invoke-WebRequest -Uri $url -OutFile $cacheZip -UseBasicParsing
}

Get-ChildItem -LiteralPath $dest -Force | Remove-Item -Recurse -Force
Expand-Archive -Path $cacheZip -DestinationPath $dest -Force

$majorMinor = ($PythonVersion -split '\.')[0..1] -join ''
$pthFile = Join-Path $dest "python$majorMinor._pth"
@"
python$majorMinor.zip
.
Lib\site-packages
import site
"@ | Set-Content -LiteralPath $pthFile -Encoding ASCII

$vsSrc = python -c "import pathlib, vapoursynth; print(pathlib.Path(vapoursynth.__file__).resolve().parent)"
if (-not $vsSrc -or -not (Test-Path -LiteralPath (Join-Path $vsSrc 'vsscript.dll'))) {
    throw "Cannot locate installed VapourSynth R77 package in current Python environment."
}

$vsDst = Join-Path $dest 'Lib/site-packages/vapoursynth'
New-Item -ItemType Directory -Force -Path $vsDst | Out-Null
foreach ($name in @('__init__.py', '__main__.py', '_cli.py', '_shell.py', '_utils.py', 'libvapoursynth.dll', 'vsscript.dll', 'vapoursynth.pyd', 'vspipe.exe')) {
    $src = Join-Path $vsSrc $name
    if (Test-Path -LiteralPath $src) {
        Copy-Item -LiteralPath $src -Destination (Join-Path $vsDst $name) -Force
    }
}

# Copy VC++ runtime DLLs alongside vsscript.dll so clean Windows installs load without VC++ redistributable
foreach ($dll in @('vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll')) {
    $cand = @(
        (Join-Path $dest $dll),
        (Join-Path $project "app-libs/$dll"),
        (Join-Path $env:SystemRoot "System32/$dll")
    ) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if ($cand) {
        Copy-Item -LiteralPath $cand -Destination (Join-Path $vsDst $dll) -Force
        if ($cand -ne (Join-Path $dest $dll)) {
            Copy-Item -LiteralPath $cand -Destination (Join-Path $dest $dll) -Force
        }
    }
}

$mb = [math]::Round(((Get-ChildItem -LiteralPath $dest -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 2)
Write-Host "Prepared portable VapourSynth runtime at $dest ($mb MB)"
