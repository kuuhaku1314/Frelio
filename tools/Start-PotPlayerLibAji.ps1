param(
    [Parameter(Mandatory = $true)][string]$Video,
    [ValidateSet(2, 4)][int]$Factor,
    [string]$Profile
)

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$player = Join-Path $project 'data/potplayer/player/PotPlayerMini64.exe'
$media = (Get-Item -LiteralPath $Video).FullName
if ($Profile -and $Factor) { throw 'Use either -Profile or -Factor.' }
if ($Factor -eq 2) { $Profile = 'both' }
if ($Factor -eq 4) { $Profile = 'both_4x' }
if (-not (Test-Path -LiteralPath $player)) { throw 'The isolated PotPlayer test copy is missing.' }
Push-Location $project
try {
    & python -c 'from potplayer.setup import configure_filter; configure_filter()'
    if ($LASTEXITCODE -ne 0) { throw 'Configuring the Frelio filter failed.' }
} finally {
    Pop-Location
}
$savedProfile = $env:FRELIO_POTPLAYER_PROFILE
$savedVideo = $env:FRELIO_POTPLAYER_VIDEO
try {
    $env:FRELIO_POTPLAYER_PROFILE = if ($Profile) { $Profile } else { $null }
    $env:FRELIO_POTPLAYER_VIDEO = $media
    Start-Process -FilePath $player -WorkingDirectory (Split-Path $player) -ArgumentList ('"{0}" /new' -f $media) -PassThru
}
finally {
    $env:FRELIO_POTPLAYER_PROFILE = $savedProfile
    $env:FRELIO_POTPLAYER_VIDEO = $savedVideo
}
