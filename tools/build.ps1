$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Error "未找到 .venv。请先安装依赖后再打包。"
    exit 1
}

$iscc = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    Write-Error "未找到 Inno Setup 6。请先安装后再打包安装程序。"
    exit 1
}

& $python -m pip install "pyinstaller>=6.11"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --noupx `
    --name "Power Studio" `
    --icon (Join-Path $root "app\icon.ico") `
    --paths $root `
    --add-data "$(Join-Path $root 'app\theme.qss');app" `
    --add-data "$(Join-Path $root 'app\icon.ico');app" `
    --add-data "$(Join-Path $root 'LICENSE');." `
    --version-file (Join-Path $root "tools\version_info.txt") `
    --distpath (Join-Path $root "dist") `
    --workpath (Join-Path $root "build") `
    (Join-Path $root "app\main.py")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $iscc /Q (Join-Path $root "installer\DigitalPowerStudio.iss")
exit $LASTEXITCODE
