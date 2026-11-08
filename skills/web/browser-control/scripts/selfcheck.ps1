# Self-check browser-control toolchain: CDP :9222, UIA windows, screencap, UIA find engine.
# Chay: powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\selfcheck.ps1
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$base = Split-Path -Parent $MyInvocation.MyCommand.Path
$ok = 0; $fail = 0
function Report([string]$name, [bool]$cond, [string]$detail) {
  if ($cond) { Write-Output ("PASS " + $name + " - " + $detail); $script:ok++ }
  else { Write-Output ("FAIL " + $name + " - " + $detail); $script:fail++ }
}
# 1) CDP :9222
try {
  $r = Invoke-WebRequest -Uri "http://127.0.0.1:9222/json/version" -TimeoutSec 3 -UseBasicParsing
  $j = $r.Content | ConvertFrom-Json
  Report "cdp" $true ("alive: " + $j.Browser)
} catch { Report "cdp" $false "no answer on :9222 - launch bin\chrome-debug.cmd" }
# 2) UIA + window enumeration
$hwnd = $null
try {
  $lines = & "$base\chrome_windows.ps1" 2>$null
  $first = @($lines | Where-Object { $_ -match "^Chromium windows" })[0]
  $line1 = @($lines | Where-Object { $_ -match "^HWND " })[0]
  if ($line1 -match "HWND (\d+)") { $hwnd = [int]$Matches[1] }
  Report "uia-windows" ([bool]$first) ([string]$first + " | first: " + [string]$line1)
} catch { Report "uia-windows" $false ("err: " + $_.Exception.Message) }
# 3) screencap
try {
  $out = "$env:LOCALAPPDATA\hermes\cache\scratch\selfcheck.png"
  $res = & "$base\screencap.ps1" -Out $out 2>$null
  Report "screencap" ((Test-Path $out) -and ($res -match "saved")) ([string]$res)
} catch { Report "screencap" $false ("err: " + $_.Exception.Message) }
# 4) UIA find engine (dump 2 elements tren cua so dau tien)
if ($hwnd) {
  try {
    $d = & "$base\uia_action.ps1" -Hwnd $hwnd -Dump 2 2>$null
    if (-not (@($d | Where-Object { $_ -match "dump" })[0])) { Start-Sleep -Milliseconds 700; $d = & "$base\uia_action.ps1" -Hwnd $hwnd -Dump 2 2>$null }
    $hasDump = [bool](@($d | Where-Object { $_ -match "dump" })[0])
    $sample = [string](@($d | Select-Object -Skip 1 -First 2))
    Report "uia-find" $hasDump ("hwnd " + $hwnd + " | " + $sample)
  } catch { Report "uia-find" $false ("err: " + $_.Exception.Message) }
} else { Report "uia-find" $false "no chrome window to test against" }
Write-Output ("== selfcheck: " + $ok + " pass / " + $fail + " fail ==")
