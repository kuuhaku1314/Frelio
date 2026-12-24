# Build a private measurement AX from the already patched tree produced by Build-PotPlayerFilter.ps1.
$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../../..')).Path
$template = Join-Path $project 'build/native/potplayer-filter'
$lab = (New-Item -ItemType Directory -Force (Join-Path $project 'build/perf-lab/play')).FullName
$source = (New-Item -ItemType Directory (Join-Path $lab "observer-$([guid]::NewGuid().ToString('N'))")).FullName
foreach ($dir in 'dep_simpleini','dep_vapoursynth','baseclasses','filter_common','vapoursynth_filter') {
    $null = New-Item -ItemType Directory (Join-Path $source $dir)
    Get-ChildItem -LiteralPath (Join-Path $template $dir) -File | Copy-Item -Destination (Join-Path $source $dir)
    if (Test-Path -LiteralPath "$template/$dir/src") {
        Copy-Item -LiteralPath "$template/$dir/src" -Destination "$source/$dir" -Recurse
    }
}
Copy-Item -LiteralPath "$template/common.props" -Destination $source
Copy-Item -LiteralPath "$PSScriptRoot/observer.h" -Destination "$source/vapoursynth_filter/src"
$file = Join-Path $source 'vapoursynth_filter/src/frame_handler.cpp'
$code = Get-Content -LiteralPath $file -Raw -Encoding utf8
function Add-Probe([string]$needle, [string]$replacement) {
    if ($script:code.Split([string[]]@($needle), [StringSplitOptions]::None).Length -ne 2) {
        throw "Expected one occurrence of $needle"
    }
    $script:code = $script:code.Replace($needle,$replacement)
}
Add-Probe '#include "filter.h"' "#include `"filter.h`"`n#include `"observer.h`""
Add-Probe 'VSFrame *frame = Format::CreateFrame(_filter._inputVideoFormat, sampleBuffer);' @'
if (!_nextSourceFrameNb) probeSample(inputSample, L"input");
    const auto beforeConvert = probeMicros();
    VSFrame *frame = Format::CreateFrame(_filter._inputVideoFormat, sampleBuffer);
    Environment::GetInstance().Log(L"BENCH input %d %lld", _nextSourceFrameNb, probeMicros() - beforeConvert);
'@
Add-Probe 'Format::WriteSample(_filter._outputVideoFormat, outputFrame, outputBuffer);' @'
if (!outputFrameNb) probeSample(outSample, L"output");
    const auto beforeConvert = probeMicros();
    Format::WriteSample(_filter._outputVideoFormat, outputFrame, outputBuffer);
    Environment::GetInstance().Log(L"BENCH output %d %lld", outputFrameNb, probeMicros() - beforeConvert);
'@
Add-Probe 'const HRESULT hr = _filter.m_pOutput->Deliver(outSample);' @'
CRefTime before;
            REFERENCE_TIME pts=0, stop=0;
            bool timed = SUCCEEDED(outSample->GetTime(&pts,&stop)) && SUCCEEDED(_filter.StreamTime(before));
            const HRESULT hr = _filter.m_pOutput->Deliver(outSample);
            CRefTime after;
            if (timed && SUCCEEDED(_filter.StreamTime(after))) {
                Environment::GetInstance().Log(L"BENCH delivery %d %lld %lld", iter->first,
                    pts - static_cast<REFERENCE_TIME>(before), pts - static_cast<REFERENCE_TIME>(after));
            }
            probeRenderer(_filter.m_pOutput, iter->first);
            if (iter->first == 24 && _filter.m_pClock) {
                ATL::CComQIPtr<IBaseFilter> clock(_filter.m_pClock);
                FILTER_INFO info{};
                if (clock && SUCCEEDED(clock->QueryFilterInfo(&info))) {
                    Environment::GetInstance().Log(L"BENCH clock %ls", info.achName);
                    if (info.pGraph) info.pGraph->Release();
                } else {
                    Environment::GetInstance().Log(L"BENCH clock external");
                }
            }
'@
Set-Content -LiteralPath $file -Value $code -Encoding utf8
$file = "$source/filter_common/src/filter.h"
$code = Get-Content -LiteralPath $file -Raw -Encoding utf8
Add-Probe 'auto DecideBufferSize(' "HRESULT AlterQuality(Quality q) override;`n    auto DecideBufferSize("
Set-Content -LiteralPath $file -Value $code -Encoding utf8
$file = "$source/filter_common/src/filter.cpp"
$code = Get-Content -LiteralPath $file -Raw -Encoding utf8
Add-Probe 'auto CSynthFilter::DecideBufferSize(' @'
HRESULT CSynthFilter::AlterQuality(Quality q) {
    const auto status = CVideoTransformFilter::AlterQuality(q);
    Environment::GetInstance().Log(L"BENCH quality %lld %lld %d %d %d",q.Late, q.TimeStamp,(int)q.Type,q.Proportion,(int)status);
    return status;
}
auto CSynthFilter::DecideBufferSize(
'@
Set-Content -LiteralPath $file -Value $code -Encoding utf8
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
& (Join-Path $vs 'Common7/Tools/Launch-VsDevShell.ps1') -Arch amd64 -SkipAutomaticLocation | Out-Null
& MSBuild.exe "$source/vapoursynth_filter/vapoursynth_filter.vcxproj" "-property:SolutionDir=$source\" "-property:Configuration=Release;Platform=x64;PlatformToolset=v143;FilterGitHash=observer" -target:Rebuild -maxCpuCount -nologo -verbosity:quiet
if ($LASTEXITCODE -ne 0) { throw 'Failed to build observer' }
Copy-Item -LiteralPath "$source/x64/Release/vapoursynth_filter_64.ax" -Destination "$lab/observer.ax"
