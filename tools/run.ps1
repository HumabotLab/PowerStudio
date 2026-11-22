$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Error "未找到 .venv。请在工程目录执行：py -3.12 -m venv .venv；.\.venv\Scripts\pip install -r requirements.txt"
    exit 1
}
& $python (Join-Path $root "app\main.py") @args
exit $LASTEXITCODE
