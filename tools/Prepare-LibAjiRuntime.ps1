$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$cache = (New-Item -ItemType Directory -Force (Join-Path $project 'build/third-party/libaji')).FullName
$archive = Join-Path $cache 'aji-windows-x64-0.35.1.zip'
if (-not (Test-Path -LiteralPath $archive)) {
    Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/the-database/animejanai-inference/releases/download/v0.35.1/aji-windows-x64.zip' -OutFile $archive
}
if ((Get-FileHash -LiteralPath $archive).Hash -ne 'E113F45EB0D651941AA2C949F06954613DCC0A948227951467B9D54A8D47FED7') {
    throw "Unexpected libaji archive. Remove $archive and retry."
}

# Keep the dispatcher and the CUDA-only backend together. Never mix in aji_trt.
$dest = (New-Item -ItemType Directory -Force (Join-Path $project 'runtime/animejanai/cuda')).FullName
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::OpenRead($archive)
try {
    foreach ($name in 'aji.dll', 'aji_cuda.dll') {
        [IO.Compression.ZipFileExtensions]::ExtractToFile($zip.GetEntry($name), (Join-Path $dest $name), $true)
    }
} finally {
    $zip.Dispose()
}
