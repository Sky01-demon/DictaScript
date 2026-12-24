param(
  [Parameter(Mandatory = $true, Position = 0)]
  [string]$FilePath,
  [string]$Subject = 'CN=Free-RPA Next (Test)',
  [string]$TimestampUrl = 'http://timestamp.digicert.com'
)

# 自签名测试用签名器（仅本机测试，不用于对外发布）。
# Tauri 的 bundle.windows.signCommand 会把待签文件路径作为 %1 传入；支持 exe / NSIS 安装包。
# 本机没有安装 Windows SDK（signtool.exe），所以用系统自带的 Set-AuthenticodeSignature 做 SHA256 签名；
# 时间戳服务器失败时自动退回「无时间戳签名」，不影响本机验证。

$ErrorActionPreference = 'Stop'

try {
  if (-not (Test-Path -LiteralPath $FilePath)) { throw "待签文件不存在：$FilePath" }
  $cert = Get-ChildItem Cert:\CurrentUser\My |
    Where-Object { $_.Subject -eq $Subject -and $_.HasPrivateKey } |
    Sort-Object NotAfter -Descending |
    Select-Object -First 1
  if (-not $cert) { throw "找不到自签名测试证书（$Subject）；请先运行 scripts/selfsigned-cert.ps1 -Action ensure" }

  $sig = $null
  $timestampError = ''
  if ($TimestampUrl) {
    try {
      $sig = Set-AuthenticodeSignature -FilePath $FilePath -Certificate $cert -HashAlgorithm SHA256 -TimestampServer $TimestampUrl -ErrorAction Stop
    } catch {
      $timestampError = $_.Exception.Message
      $sig = $null
    }
  }
  if ($null -eq $sig -or $null -eq $sig.SignerCertificate) {
    $sig = Set-AuthenticodeSignature -FilePath $FilePath -Certificate $cert -HashAlgorithm SHA256 -ErrorAction Stop
  }
  if ($null -eq $sig -or $null -eq $sig.SignerCertificate) { throw "Set-AuthenticodeSignature 没有产生签名" }

  $ts = [bool]$sig.TimeStamperCertificate
  $line = "[sign-selfsigned] $([System.IO.Path]::GetFileName($FilePath)) | status=$($sig.Status) | signer=$($sig.SignerCertificate.Subject) | timestamp=$ts"
  if ($timestampError -and -not $ts) { $line += " | timestampFallback=$timestampError" }
  Write-Output $line
  exit 0
}
catch {
  Write-Output ("[sign-selfsigned] FAILED: " + $_.Exception.Message)
  exit 1
}
