param([switch]$StageOnly)

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $desktop = Join-Path $PSScriptRoot 'desktop'
    $tauri = Join-Path $desktop 'src-tauri'
    $package = Join-Path $PSScriptRoot 'build/package/Frelio'
    New-Item -ItemType Directory -Force $package | Out-Null

    Push-Location $desktop
    try {
        if (-not (Test-Path -LiteralPath (Join-Path $desktop 'node_modules'))) {
            npm install
            if ($LASTEXITCODE -ne 0) { throw "npm install exited with $LASTEXITCODE" }
        }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Frontend build exited with $LASTEXITCODE" }
    } finally {
        Pop-Location
    }

    Push-Location $tauri
    try {
        cargo build --release --features custom-protocol
        if ($LASTEXITCODE -ne 0) { throw "cargo build --release exited with $LASTEXITCODE" }
    } finally {
        Pop-Location
    }

    $exe = Join-Path $tauri 'target/release/frelio.exe'
    if (-not (Test-Path -LiteralPath $exe)) {
        throw "Expected release executable at $exe"
    }
    Copy-Item -LiteralPath $exe -Destination (Join-Path $package 'Frelio.exe') -Force
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'rules.json') -Destination (Join-Path $package 'rules.json') -Force
    if (-not $StageOnly) {
        Copy-Item -LiteralPath $exe -Destination (Join-Path $PSScriptRoot 'Frelio.exe') -Force
    }
} finally {
    Pop-Location
}
