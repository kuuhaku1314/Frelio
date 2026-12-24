param([string]$CudaSdk=$env:CUDA_PATH)
$ErrorActionPreference='Stop'
if (-not (Test-Path -LiteralPath "$CudaSdk/include/cuda.h")) { throw "Supply a CUDA SDK path." }
$vswhere=Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs=& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
& (Join-Path $vs 'Common7/Tools/Launch-VsDevShell.ps1') -Arch amd64 -SkipAutomaticLocation | Out-Null
$dir=New-Item -ItemType Directory -Force -Path "$PSScriptRoot/../../../build/perf-lab/interop"
foreach ($probe in 'interop','upload') {
    & cl.exe /O2 /W3 /std:c++17 /nologo /EHsc /D NOMINMAX "/I$CudaSdk/include" "/Fo$dir/$probe.obj" "/Fe$dir/$probe.exe" "$PSScriptRoot/$probe.cpp" /link "/LIBPATH:$CudaSdk/lib/x64" cuda.lib dxgi.lib d3d11.lib d3dcompiler.lib
    if ($LASTEXITCODE) { throw "Failed to build $probe" }
}
