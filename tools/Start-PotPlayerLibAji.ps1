param(
    [Parameter(Mandatory = $true)][string]$Video,
    [string]$Profile
)

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$player = Join-Path $project 'data/potplayer/player/PotPlayerMini64.exe'
$media = (Get-Item -LiteralPath $Video).FullName
if (-not (Test-Path -LiteralPath $player)) { throw 'The isolated PotPlayer test copy is missing.' }
Push-Location $project
try {
    & python -c 'from potplayer.setup import configure_filter; configure_filter()'
    if ($LASTEXITCODE -ne 0) { throw 'Configuring the Frelio filter failed.' }
} finally {
    Pop-Location
}
$savedProfile = $env:FRELIO_POTPLAYER_PROFILE
try {
    $env:FRELIO_POTPLAYER_PROFILE = if ($Profile) { $Profile } else { $null }
    Start-Process -FilePath $player -WorkingDirectory (Split-Path $player) -ArgumentList ('"{0}" /new' -f $media) -PassThru
}
finally {
    $env:FRELIO_POTPLAYER_PROFILE = $savedProfile
}
