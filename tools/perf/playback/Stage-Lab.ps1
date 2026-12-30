# Build a *local* isolated test installation. No system filter registration or player settings edits.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Stock,
    [Parameter(Mandatory=$true)][string]$Player,
    [Parameter(Mandatory=$true)][string]$Pair,
    [string]$Bridge,
    [string]$Inference,
    [switch]$Baseline,
    [Parameter(Mandatory=$true)][string]$Destination
)
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path "$PSScriptRoot/../../..").Path
$Stock = (Resolve-Path -LiteralPath $Stock).Path
$Player = (Resolve-Path -LiteralPath $Player).Path
$Pair = (Resolve-Path -LiteralPath $Pair).Path
if (!$Baseline) {
    if (!$Bridge -or !$Inference) { throw 'Specify -Bridge and -Inference or select -Baseline.' }
    $Inference = (Resolve-Path -LiteralPath $Inference).Path
    $Bridge = (Resolve-Path -LiteralPath $Bridge).Path
}
if (Test-Path -LiteralPath $Destination) {throw "Use a fresh destination. $Destination already exists."}
$required = @("$Stock/Frelio.exe","$Stock/config/rules.json","$Stock/runtime/vapoursynth/python.exe",
                  "$Player/PotPlayerMini64.exe","$Player/PotPlayer64.dll",
                  "$Pair/FrelioVideoRenderer64.ax")
if (!$Baseline) {
    $required += @("$Pair/frelio_vapoursynth_filter_64.ax",
                  "$Inference/aji.dll","$Inference/aji_cuda.dll","$Bridge/frelio_libaji.dll")
}
foreach ($path in $required) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {throw "Missing $path"}
}
$dst = (New-Item -ItemType Directory -Path $Destination).FullName
if ($dst.StartsWith($Stock + '\',[StringComparison]::OrdinalIgnoreCase)) {throw 'The output must be outside the original package.'}
# Only copy the clean distribution. Never copy user state, history or registry settings.
foreach ($name in 'assets','config','frelio','docs','LICENSES','mpv','potplayer','runtime','data') {
    Copy-Item -LiteralPath "$Stock/$name" -Destination "$dst/$name" -Recurse
}
Get-ChildItem -LiteralPath $Stock -File | Where-Object Extension -In '.exe','.md','.py','.json','' | Copy-Item -Destination $dst
if (!$Baseline) {
    foreach ($name in 'pipeline.py','frelio.vpy') {
        Copy-Item -LiteralPath "$project/potplayer/$name" -Destination "$dst/potplayer"
    }
}
$null = New-Item -ItemType Directory -Path "$dst/lab-player","$dst/renderer"
Get-ChildItem -LiteralPath $Player -File | Where-Object {
    $_.Name -eq 'PotPlayerMini64.exe' -or $_.Extension -eq '.dll'
} | Copy-Item -Destination "$dst/lab-player"
Copy-Item -LiteralPath "$Pair/FrelioVideoRenderer64.ax" -Destination "$dst/renderer"
if ($Baseline) {
    Set-Content -LiteralPath "$dst/stock-mode" -Value 'Use original binaries without experimental flags' -Encoding ASCII
} else {
    Copy-Item -LiteralPath "$Pair/frelio_vapoursynth_filter_64.ax" -Destination "$dst/data/potplayer/external-filter"
    Copy-Item -LiteralPath "$Bridge/frelio_libaji.dll" -Destination "$dst/data/potplayer"
    Copy-Item -LiteralPath "$Inference/aji.dll","$Inference/aji_cuda.dll" -Destination "$dst/runtime/animejanai/cuda"
}
Copy-Item -LiteralPath "$PSScriptRoot/lab_player.py","$PSScriptRoot/lab-player.template" -Destination $dst
$env:PYTHONDONTWRITEBYTECODE = '1'
& "$dst/runtime/vapoursynth/python.exe" -B -X utf8 "$dst/lab_player.py" --prepare
if ($LASTEXITCODE) {throw 'Failed to initialize the lab player'}
$labels = @('rules','rife','vfg')
if (!$Baseline) { $labels += 'cpu','vfg-paced','vfg-lazy','vfg-reference' }
foreach ($label in $labels) {
    $switch = switch ($label) {
        'cpu'       { '--cpu' }
        'vfg-paced' { '--profile vfg --pace' }
        'vfg-lazy'  { '--profile vfg --lazy' }
        'vfg-reference' { '--profile vfg --no-feedback' }
        default     { "--profile $label" }
    }
    $lines = @('@echo off','setlocal',('"%~dp0runtime\vapoursynth\pythonw.exe" -B -X utf8 "%~dp0lab_player.py" '+$switch+' %*'))
    $lines | Set-Content -LiteralPath "$dst/Play-$label.cmd" -Encoding ASCII
}
Get-Item "$dst/Play-rules.cmd"
