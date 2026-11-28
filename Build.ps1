param([switch]$StageOnly)

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $spec = (New-Item -ItemType Directory -Force (Join-Path $PSScriptRoot 'build/pyinstaller')).FullName
    $package = Join-Path $PSScriptRoot 'build/package'
    $rulesData = "$(Join-Path $PSScriptRoot 'rules.json');."
    $inputData = "$(Join-Path $PSScriptRoot 'input.conf');."
    $icon = Join-Path $PSScriptRoot 'assets/frelio.ico'
    python -m PyInstaller --noconfirm --windowed --onedir --contents-directory app-libs --name Frelio --workpath (Join-Path $spec 'work') --specpath $spec --distpath $package --icon $icon --add-data "$icon;assets" --add-data $rulesData --add-data $inputData (Join-Path $PSScriptRoot 'frelio.py')
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller exited with $LASTEXITCODE" }
    if (-not $StageOnly) {
        Copy-Item -LiteralPath (Join-Path $package 'Frelio/app-libs') -Destination . -Recurse -Force
        Copy-Item -LiteralPath (Join-Path $package 'Frelio/Frelio.exe') -Destination .\Frelio.exe -Force
    }
} finally {
    Pop-Location
}
