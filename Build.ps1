param([switch]$StageOnly)

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $spec = (New-Item -ItemType Directory -Force (Join-Path $PSScriptRoot 'build/pyinstaller')).FullName
    $package = Join-Path $PSScriptRoot 'build/package'
    $icon = Join-Path $PSScriptRoot 'assets/frelio.ico'
    $reference = Join-Path $PSScriptRoot 'assets/performance-rtx5090.json'
    python -m PyInstaller --noconfirm --windowed --onedir --contents-directory app-libs --name Frelio --workpath (Join-Path $spec 'work') --specpath $spec --distpath $package --icon $icon --add-data "$icon;assets" --add-data "$reference;assets" (Join-Path $PSScriptRoot 'frelio.py')
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller exited with $LASTEXITCODE" }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'rules.json') -Destination (Join-Path $package 'Frelio/rules.json')
    if (-not $StageOnly) {
        Copy-Item -LiteralPath (Join-Path $package 'Frelio/app-libs') -Destination . -Recurse -Force
        Copy-Item -LiteralPath (Join-Path $package 'Frelio/Frelio.exe') -Destination .\Frelio.exe -Force
    }
} finally {
    Pop-Location
}
