param(
  [ValidateSet('ensure', 'trust', 'untrust', 'remove', 'info', 'verify')]
  [string]$Action = 'ensure',
  [string]$Subject = 'CN=Free-RPA Next (Test)',
  [string]$OutCer = '',
  [string]$Target = '',
  [string]$ResultFile = ''
)

# Free-RPA Next 自签名测试证书辅助脚本（仅本机测试，切勿用于对外发布）。
# - 私钥不可导出（KeyExportPolicy NonExportable），只导出公开证书 .cer；
# - trust 把测试证书加入当前用户「受信任根证书」，仅用于本机验证签名状态；untrust 可撤销；
# - 结果同时写入 -ResultFile（UTF-8 JSON），避免 PowerShell 控制台编码把中文路径弄乱。

$ErrorActionPreference = 'Stop'

function Get-TestCert {
  Get-ChildItem Cert:\CurrentUser\My |
    Where-Object { $_.Subject -eq $Subject -and $_.HasPrivateKey } |
    Sort-Object NotAfter -Descending |
    Select-Object -First 1
}

function Get-TestRoots {
  Get-ChildItem Cert:\CurrentUser\Root -ErrorAction SilentlyContinue |
    Where-Object { $_.Subject -eq $Subject }
}

function Export-PublicCer([System.Security.Cryptography.X509Certificates.X509Certificate2]$Cert, [string]$Path) {
  if (-not $Path) { return '' }
  $dir = Split-Path -Parent $Path
  if ($dir) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
  Export-Certificate -Cert $Cert -FilePath $Path -Type CERT | Out-Null
  return $Path
}

function Cert-Info([System.Security.Cryptography.X509Certificates.X509Certificate2]$Cert, [string]$CerPath) {
  $roots = @(Get-TestRoots)
  $trusted = $false
  if ($Cert) { $trusted = [bool]($roots | Where-Object { $_.Thumbprint -eq $Cert.Thumbprint }) }
  return [ordered]@{
    action = $Action
    subject = $Subject
    hasCert = [bool]$Cert
    thumbprint = if ($Cert) { $Cert.Thumbprint } else { '' }
    notBefore = if ($Cert) { $Cert.NotBefore.ToString('o') } else { '' }
    notAfter = if ($Cert) { $Cert.NotAfter.ToString('o') } else { '' }
    hasPrivateKey = if ($Cert) { [bool]$Cert.HasPrivateKey } else { $false }
    friendlyName = if ($Cert) { $Cert.FriendlyName } else { '' }
    cerPath = $CerPath
    trustedRoot = $trusted
  }
}

function Write-Result($Obj) {
  $json = $Obj | ConvertTo-Json -Depth 6 -Compress
  if ($ResultFile) {
    $dir = Split-Path -Parent $ResultFile
    if ($dir) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [System.IO.File]::WriteAllText($ResultFile, $json, (New-Object System.Text.UTF8Encoding($false)))
  }
  Write-Output $json
}

try {
  if ($Action -eq 'verify') {
    if (-not $Target -or -not (Test-Path -LiteralPath $Target)) { throw "verify 需要存在的 -Target 文件：$Target" }
    $sig = Get-AuthenticodeSignature -LiteralPath $Target
    $signer = $sig.SignerCertificate
    $ts = $sig.TimeStamperCertificate
    $obj = [ordered]@{
      action = 'verify'
      target = $Target
      status = [string]$sig.Status
      statusMessage = [string]$sig.StatusMessage
      signerSubject = if ($signer) { $signer.Subject } else { '' }
      signerThumbprint = if ($signer) { $signer.Thumbprint } else { '' }
      signerNotAfter = if ($signer) { $signer.NotAfter.ToString('o') } else { '' }
      timestampSubject = if ($ts) { $ts.Subject } else { '' }
      hasSignature = [bool]$signer
    }
    Write-Result $obj
    exit 0
  }

  if ($Action -eq 'ensure') {
    $cert = Get-TestCert
    if (-not $cert) {
      $cert = New-SelfSignedCertificate `
        -Type CodeSigningCert `
        -Subject $Subject `
        -CertStoreLocation 'Cert:\CurrentUser\My' `
        -KeyExportPolicy NonExportable `
        -NotAfter (Get-Date).AddYears(2) `
        -FriendlyName 'Free-RPA Next Self-Signed TEST ONLY (DO NOT SHIP)' `
        -KeyUsage DigitalSignature
    }
    $cer = Export-PublicCer $cert $OutCer
    Write-Result (Cert-Info $cert $cer)
    exit 0
  }

  if ($Action -eq 'trust') {
    $cert = Get-TestCert
    if (-not $cert) { throw "未找到测试证书（$Subject），请先运行 -Action ensure" }
    $cer = $OutCer
    if (-not $cer) {
      $cer = Join-Path ([System.IO.Path]::GetTempPath()) 'Free-RPA-Next-Test.cer'
    }
    Export-PublicCer $cert $cer | Out-Null
    $roots = @(Get-TestRoots)
    if (-not ($roots | Where-Object { $_.Thumbprint -eq $cert.Thumbprint })) {
      # Import-Certificate 写 Root 会弹「安全警告」UI（非交互会话直接失败）；certutil -user -addstore 可静默写入当前用户根。
      $certutil = Join-Path $env:SystemRoot 'System32\certutil.exe'
      & $certutil -user -addstore -f Root $cer | Out-Null
      if ($LASTEXITCODE -ne 0) { throw "certutil 写入受信任根失败（exit=$LASTEXITCODE）" }
    }
    Write-Result (Cert-Info $cert $cer)
    exit 0
  }

  if ($Action -eq 'untrust') {
    $roots = @(Get-TestRoots)
    $removed = 0
    $certutil = Join-Path $env:SystemRoot 'System32\certutil.exe'
    foreach ($r in $roots) {
      try {
        & $certutil -user -delstore Root $r.Thumbprint | Out-Null
        $removed++
      } catch { }
    }
    $cert = Get-TestCert
    $obj = Cert-Info $cert ''
    $obj['removedRootCount'] = $removed
    Write-Result $obj
    exit 0
  }

  if ($Action -eq 'remove') {
    $roots = @(Get-TestRoots)
    $certutil = Join-Path $env:SystemRoot 'System32\certutil.exe'
    foreach ($r in $roots) {
      try { & $certutil -user -delstore Root $r.Thumbprint | Out-Null } catch { }
    }
    $mine = @(Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.Subject -eq $Subject })
    $removed = 0
    foreach ($c in $mine) {
      try { Remove-Item -LiteralPath $c.PSPath -Force -ErrorAction Stop; $removed++ } catch { }
    }
    $obj = [ordered]@{ action = 'remove'; subject = $Subject; removedMyCount = $removed; hasCert = $false; trustedRoot = $false }
    Write-Result $obj
    exit 0
  }

  # info
  $cert = Get-TestCert
  Write-Result (Cert-Info $cert '')
  exit 0
}
catch {
  $msg = $_.Exception.Message
  $obj = [ordered]@{ action = $Action; error = $msg; subject = $Subject }
  try { Write-Result $obj } catch { Write-Output $msg }
  exit 1
}
