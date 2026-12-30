#Requires -Version 7.0
# Keep a failed or interrupted download separate from the last verified file.
function Get-VerifiedArchive {
    param(
        [Parameter(Mandatory)][string]$Uri,
        [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$Sha256,
        [Parameter(Mandatory)][string]$Path,
        [switch]$Offline
    )
    if ((Test-Path -LiteralPath $Path -PathType Leaf) -and
        (Get-FileHash -LiteralPath $Path).Hash -eq $Sha256) { return }
    if ($Offline) { throw "Missing or invalid cache: $Path. Retry without -SkipBuild." }

    $temp = "$Path.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        Invoke-WebRequest -Uri $Uri -OutFile $temp -ErrorAction Stop
        if ((Get-FileHash -LiteralPath $temp).Hash -ne $Sha256) {
            throw "SHA-256 mismatch for $Uri. Cache not replaced: $Path"
        }
        [IO.File]::Move($temp, $Path, $true)
    } finally {
        [IO.File]::Delete($temp)
    }
}
