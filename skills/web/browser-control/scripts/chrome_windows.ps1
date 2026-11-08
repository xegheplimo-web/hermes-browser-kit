[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class WinProc {
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
}
"@
$root = [System.Windows.Automation.AutomationElement]::RootElement
$clsCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ClassNameProperty, "Chrome_WidgetWin_1")
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $clsCond)
Write-Output ("Chromium windows: " + $wins.Count)
foreach ($w in $wins) {
  try {
    $h = $w.Current.NativeWindowHandle
    $nm = $w.Current.Name; if ($nm.Length -gt 80) { $nm = $nm.Substring(0,80) }
    $pid2 = [uint32]0
    $null = [WinProc]::GetWindowThreadProcessId([IntPtr]$h, [ref]$pid2)
    $pname = "?"
    $pr = Get-Process -Id $pid2 -ErrorAction SilentlyContinue
    if ($pr) { $pname = $pr.ProcessName }
    $tag = ""
    if ($pname -eq "chrome") {
      $cmd = ""
      try { $prc = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $pid2) -ErrorAction SilentlyContinue; if ($prc) { $cmd = [string]$prc.CommandLine } } catch {}
      if ($cmd -match "chrome-debug") { $tag = " / HERMES-DEBUG" } else { $tag = " / USER" }
    }
    $minf = ""
    if ([WinProc]::IsIconic([IntPtr]$h)) { $minf = " [MINIMIZED]" }
    Write-Output ("HWND " + $h + " [" + $pname + $tag + "] [" + $nm + "]" + $minf)
    if ($h -ne 0) {
      $tabCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::TabItem)
      $tabs = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, $tabCond)
      foreach ($t in $tabs) {
        $n = $t.Current.Name; if ($n.Length -gt 65) { $n = $n.Substring(0,65) }
        Write-Output ("    tab [" + $n + "] sel=" + $t.Current.IsSelected)
      }
    }
  } catch {}
}
