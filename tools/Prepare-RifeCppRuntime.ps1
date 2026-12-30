$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$name = 'rife.cpp-0.2.1-mpv-windows-x64'
$cache = (New-Item -ItemType Directory -Force (Join-Path $project 'build/third-party/rifecpp')).FullName
$archive = Join-Path $cache "$name.zip"
if (-not (Test-Path -LiteralPath $archive)) {
    Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/playeriv65/rife.cpp/releases/download/v0.2.1/$name.zip" -OutFile $archive
}
if ((Get-FileHash -LiteralPath $archive).Hash -ne 'FE205FDCECE8CB4A74034A360A9EF5E8AFD10BEA4F24C9A6CAF1AB3DC951545B') {
    throw "Unexpected rife.cpp archive. Remove $archive and retry."
}

$dest = Join-Path $project 'runtime/rifecpp'
New-Item -ItemType Directory -Force (Join-Path $dest 'models') | Out-Null
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::OpenRead($archive)
try {
    foreach ($file in 'rifecpp.dll', 'models/rife-4.25.lite-exits.gguf', 'LICENSE', 'NOTICE') {
        [IO.Compression.ZipFileExtensions]::ExtractToFile($zip.GetEntry("$name/$file"), (Join-Path $dest $file), $true)
    }
} finally {
    $zip.Dispose()
}
