param(
  [string]$Python = "",
  [string]$Target = ""
)
$ErrorActionPreference = "Stop"
if (-not $Target) { $Target = Join-Path $env:APPDATA "free-rpa\python-modules" }
$root = Split-Path $PSScriptRoot -Parent
$req = Join-Path $PSScriptRoot "optional-ocr-requirements.txt"
if (-not $Python) {
  $guesses = @(
    (Join-Path $root "src-python\.venv\Scripts\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312-64\python.exe")
  )
  foreach ($g in $guesses) { if (Test-Path -LiteralPath $g) { $Python = $g; break } }
  if (-not $Python) {
    try {
      $found = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
      if ($LASTEXITCODE -eq 0 -and $found) { $Python = ($found | Select-Object -Last 1).Trim() }
    } catch {}
  }
}
if (-not $Python -or -not (Test-Path -LiteralPath $Python)) {
throw "未找到 Python 3.12。OCR 可选组件与 DictaScript 内置 Python 3.12 匹配，请先安装 Python 3.12，或 -Python 指定 python.exe。"
}
Write-Host "[optional-ocr] Python = $Python"
Write-Host "[optional-ocr] target = $Target"
New-Item -ItemType Directory -Force -Path $Target | Out-Null
$mirror = if ($env:PIP_INDEX_URL) { $env:PIP_INDEX_URL } else { "https://pypi.tuna.tsinghua.edu.cn/simple" }
$env:PYTHONUTF8 = "1"; $env:PYTHONIOENCODING = "utf-8"
& $Python -m pip install --disable-pip-version-check --no-input --target $Target -i $mirror -r $req
if ($LASTEXITCODE -ne 0) { throw "可选 OCR 组件安装失败，exit=$LASTEXITCODE" }
Write-Host "[optional-ocr] 已安装到 $Target。重启 DictaScript 后，image.ocr 会使用 ddddocr。"
Write-Host "[optional-ocr] 可选组件不会进入默认安装包；不需要 OCR 时不安装。"
