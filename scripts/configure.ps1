# Setup wizard: exchange, testnet, paper/live, risk, keys. Everything stays on this computer.
$root = Split-Path $PSScriptRoot -Parent
$cfgPath = Join-Path $root "config.yaml"
$envPath = Join-Path $root ".env"
if (-not (Test-Path $cfgPath)) { Copy-Item (Join-Path $root "config.example.yaml") $cfgPath }
if (-not (Test-Path $envPath)) { Copy-Item (Join-Path $root ".env.example") $envPath }
$cfg = Get-Content $cfgPath

function Set-Yaml($pattern, $newLine) {
  $done = $false
  $script:cfg = $script:cfg | ForEach-Object { if (-not $done -and $_ -match $pattern) { $done = $true; $newLine } else { $_ } }
}

Write-Host "=== Exchange ==="
$ex = @(
  @{n="Binance";  id="binanceusdm"; fee="0.0005";  test=$true},
  @{n="Bybit";    id="bybit";       fee="0.00055"; test=$true},
  @{n="OKX";      id="okx";         fee="0.0005";  test=$false},
  @{n="Bitget";   id="bitget";      fee="0.0006";  test=$false},
  @{n="Gate";     id="gate";        fee="0.0005";  test=$false},
  @{n="KuCoin";   id="kucoinfutures"; fee="0.0006"; test=$false}
)
for ($i = 0; $i -lt $ex.Count; $i++) { Write-Host ("  {0}) {1}" -f ($i + 1), $ex[$i].n) }
Write-Host "  7) other (type a ccxt exchange id)"
$c = Read-Host "Choose 1-7 (Enter = keep current)"
if ($c -match '^[1-6]$') {
  $e = $ex[[int]$c - 1]
  Set-Yaml '^\s+id:\s' "  id: $($e.id)           # chosen in configure.bat"
  Set-Yaml '^\s+taker_fee:' "  taker_fee: $($e.fee)       # per side, used for sizing and paper/backtest PnL"
  if ($e.test) {
    $t = Read-Host "Use the $($e.n) TESTNET (fake money on the exchange)? y/n"
    Set-Yaml '^\s+sandbox:' ("  sandbox: " + $(if ($t -eq 'y') { 'true' } else { 'false' }))
  } else { Set-Yaml '^\s+sandbox:' "  sandbox: false" }
} elseif ($c -eq '7') {
  $id = (Read-Host "ccxt exchange id (e.g. kucoinfutures, htx, bingx)").Trim()
  if ($id) { Set-Yaml '^\s+id:\s' "  id: $id"; Set-Yaml '^\s+sandbox:' "  sandbox: false" }
}

Write-Host "`n=== Mode ==="
$m = Read-Host "1) paper (simulated money)  2) live (REAL orders)   [Enter = keep current]"
if ($m -eq '1') { Set-Yaml '^mode:' "mode: paper" }
if ($m -eq '2') { Set-Yaml '^mode:' "mode: live" }

Write-Host "`n=== Risk per trade (S1) ==="
$r = Read-Host "Percent of equity lost on a stop, e.g. 1, 1.5, 2   [Enter = keep 1.5]"
if ($r -match '^[0-9]+([.,][0-9]+)?$') {
  $v = [double]($r -replace ',', '.') / 100
  if ($v -gt 0 -and $v -le 0.05) { Set-Yaml '^\s+risk_per_trade:' ("    risk_per_trade: {0}" -f $v.ToString([Globalization.CultureInfo]::InvariantCulture)) }
  else { Write-Host "Ignored: must be between 0 and 5%" }
}
Set-Content -Path $cfgPath -Value $cfg -Encoding utf8

Write-Host "`n=== Keys (stay in .env on this computer; Enter = skip) ==="
$lines = Get-Content $envPath
function Set-Var($name, $prompt) {
  $v = (Read-Host $prompt).Trim()
  if ($v -eq "") { return }
  $script:lines = @($script:lines | Where-Object { $_ -notmatch "^\s*$name\s*=" }) + "$name=$v"
}
Set-Var "EXCHANGE_API_KEY" "Exchange API key (trading ON, withdrawals OFF)"
Set-Var "EXCHANGE_API_SECRET" "Exchange API secret"
Set-Var "EXCHANGE_API_PASSWORD" "API passphrase (OKX/Bitget/KuCoin only)"
Set-Var "TELEGRAM_BOT_TOKEN" "Telegram bot token (optional)"
Set-Var "TELEGRAM_CHAT_ID" "Telegram chat id (optional)"
Set-Var "LLM_API_KEY" "LLM key for the optional news veto (optional)"
Set-Content -Path $envPath -Value $lines -Encoding ascii
Write-Host "`nSaved. Now run scripts\check.bat"
