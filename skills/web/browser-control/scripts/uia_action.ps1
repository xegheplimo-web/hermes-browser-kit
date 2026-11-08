param(
  [Parameter(Mandatory=$true)][int]$Hwnd,
  [string]$Find = "",
  [string]$FindFile = "",
  [ValidateSet("exact","prefix","contains","regex")][string]$Match = "exact",
  [string]$CtrlType = "",
  [switch]$Click,
  [int]$Pick = 0,
  [int]$WaitMs = 2500,
  [int]$Dump = 0,
  [int]$MinY = 0,
  [int]$MaxY = 2100,
  [switch]$FgOnly
)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
if ($FindFile) { $Find = ([System.IO.File]::ReadAllText($FindFile, [System.Text.Encoding]::UTF8)).Trim() }
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class NativeInput {
  [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
  [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, UIntPtr e);
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  public struct POINT { public int X; public int Y; }
}
"@
[void][NativeInput]::SetThreadDpiAwarenessContext([IntPtr](-4))
function Force-Foreground([IntPtr]$hh) {
  if ([NativeInput]::IsIconic($hh)) { $null = [NativeInput]::ShowWindow($hh, 9); Start-Sleep -Milliseconds 450 }
  [NativeInput]::keybd_event(0x12,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 50
  $null = [NativeInput]::SetForegroundWindow($hh)
  [NativeInput]::keybd_event(0x12,0,2,[UIntPtr]::Zero); Start-Sleep -Milliseconds 450
}
function Invoke-ClickAt([int]$x, [int]$y) {
  $p0 = New-Object NativeInput+POINT
  $null = [NativeInput]::GetCursorPos([ref]$p0)
  $null = [NativeInput]::SetCursorPos($x, $y); Start-Sleep -Milliseconds 130
  [NativeInput]::mouse_event(0x0002,0,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 80
  [NativeInput]::mouse_event(0x0004,0,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 200
  $null = [NativeInput]::SetCursorPos($p0.X, $p0.Y)
}
$h = [IntPtr]$Hwnd
$root = [System.Windows.Automation.AutomationElement]::RootElement
$clsCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ClassNameProperty, "Chrome_WidgetWin_1")
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $clsCond)
$w = $null
foreach ($x in $wins) { if ($x.Current.NativeWindowHandle -eq $Hwnd) { $w = $x } }
if (-not $w) { Write-Output ("ERROR: no Chrome window with HWND " + $Hwnd); exit 2 }
if ($FgOnly) { Force-Foreground $h; Write-Output "foregrounded"; exit 0 }
$hits = @()
if ($Find) {
  for ($attempt = 1; $attempt -le 3; $attempt++) {
    $hits = @()
    $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) {
      try {
        $n = $e.Current.Name
        if (-not $n) { continue }
        $ok = $false
        switch ($Match) {
          "exact"    { $ok = ($n -eq $Find) }
          "prefix"   { $ok = $n.StartsWith($Find) }
          "contains" { $ok = $n.Contains($Find) }
          "regex"    { $ok = ($n -match $Find) }
        }
        if (-not $ok) { continue }
        $ct = $e.Current.ControlType.ProgrammaticName.Replace("ControlType.","")
        if ($CtrlType -and $ct -ne $CtrlType) { continue }
        $br = $e.Current.BoundingRectangle
        if ($br.Width -le 0 -or $br.Height -le 0) { continue }
        if ($br.Y -lt $MinY -or $br.Y -gt $MaxY) { continue }
        $hits += [pscustomobject]@{ El=$e; Name=$n; CT=$ct; X=$br.X; Y=$br.Y; W=$br.Width; H=$br.Height }
      } catch {}
    }
    if ($hits.Count -gt 0) { break }
    if ($attempt -lt 3) { Write-Output ("retry " + $attempt + " (a11y waking) ..."); Start-Sleep -Milliseconds 700 }
  }
  Write-Output ("matches: " + $hits.Count)
  $i = 0
  foreach ($hh in $hits) {
    $nn = $hh.Name; if ($nn.Length -gt 85) { $nn = $nn.Substring(0,85) }
    $scrw = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $ofs = ""
    if ($hh.Y -lt $scrw.Y -or $hh.Y -gt ($scrw.Y + $scrw.Height - 8)) { $ofs = " (off-screen)" }
    Write-Output ("[" + $i + "] " + $hh.CT + " [" + $nn + "] @" + [int]$hh.X + "," + [int]$hh.Y + " " + [int]$hh.W + "x" + [int]$hh.H + $ofs)
    $i++
  }
  if ($Click -and $hits.Count -gt 0) {
    $t = $hits[[Math]::Min($Pick, $hits.Count - 1)]
    $scr = [System.Windows.Forms.SystemInformation]::VirtualScreen
    $cx = [int]($t.X + $t.W/2); $cy = [int]($t.Y + $t.H/2)
    if ($cy -lt $scr.Y -or $cy -gt ($scr.Y + $scr.Height) -or $cx -lt $scr.X -or $cx -gt ($scr.X + $scr.Width)) {
      try {
        $pat = $t.El.GetCurrentPattern([System.Windows.Automation.ScrollItemPattern]::Pattern)
        $pat.ScrollIntoView(); Start-Sleep -Milliseconds 900
        $br2 = $t.El.Current.BoundingRectangle
        $cx = [int]($br2.X + $br2.Width/2); $cy = [int]($br2.Y + $br2.Height/2)
        Write-Output ("ScrollIntoView -> @" + $cx + "," + $cy)
      } catch {}
    }
    if ($cy -lt $scr.Y -or $cy -gt ($scr.Y + $scr.Height) -or $cx -lt $scr.X -or $cx -gt ($scr.X + $scr.Width)) {
      Write-Output ("WARN: target off-screen (@" + $cx + "," + $cy + ") - scroll first (send_input -Mode keys -Keys '{PGDN}') then retry")
    } else {
      Force-Foreground $h
      Write-Output ("CLICK: " + $t.Name)
      Invoke-ClickAt $cx $cy
      Start-Sleep -Milliseconds $WaitMs
    }
  }
}
if ($Dump -gt 0) {
  $all2 = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
  $seen = @{}; $c = 0
  Write-Output ("--- dump (max " + $Dump + ") ---")
  foreach ($e in $all2) {
    try {
      $n = $e.Current.Name
      if (-not $n) { continue }
      $ct = $e.Current.ControlType.ProgrammaticName.Replace("ControlType.","")
      if ($ct -eq "Group" -or $ct -eq "Pane" -or $ct -eq "Custom") { continue }
      $br = $e.Current.BoundingRectangle
      if ($br.Y -lt $MinY -or $br.Y -gt $MaxY) { continue }
      $key = $ct + "|" + $n
      if ($seen.ContainsKey($key)) { continue }
      $seen[$key] = 1
      $nn = $n; if ($nn.Length -gt 85) { $nn = $nn.Substring(0,85) }
      Write-Output ("  " + $ct + " [" + $nn + "] @" + [int]$br.X + "," + [int]$br.Y)
      $c++
      if ($c -ge $Dump) { break }
    } catch {}
  }
}
