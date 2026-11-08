param(
  [Parameter(Mandatory=$true)][int]$Hwnd,
  [ValidateSet("foreground","click","wheel","keys","rect")][string]$Mode = "foreground",
  [int]$X = 0, [int]$Y = 0,
  [int]$Notches = 6, [switch]$Up,
  [string]$Keys = ""
)
# Real OS input toi cua so dich — foreground (ALT dance) bat buoc truoc click/keys.
# Vi du:
#   -Mode foreground -Hwnd 123            # dua cua so len truoc (ALT->SetForeground->ALT)
#   -Mode click -Hwnd 123 -X 500 -Y 300   # click trai tai toa do man hinh
#   -Mode wheel -Hwnd 123 -X 500 -Y 300 -Notches 6 [-Up]
#   -Mode keys  -Hwnd 123 -Keys "{PGDN}"  # gui phim (SendKeys syntax) toi cua so foreground
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class N3 {
  [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
  [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, int d, UIntPtr e);
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  public struct POINT { public int X; public int Y; }
  public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
}
"@
Add-Type -AssemblyName System.Windows.Forms
[void][N3]::SetThreadDpiAwarenessContext([IntPtr](-4))
$h = [IntPtr]$Hwnd
if ([N3]::IsIconic($h)) { $null = [N3]::ShowWindow($h, 9); Start-Sleep -Milliseconds 450 }
[N3]::keybd_event(0x12,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 50
$null = [N3]::SetForegroundWindow($h)
[N3]::keybd_event(0x12,0,2,[UIntPtr]::Zero); Start-Sleep -Milliseconds 500
$fgNow = [N3]::GetForegroundWindow()
Write-Output ("fg=" + $fgNow + " ok=" + ($fgNow.ToInt64() -eq $h.ToInt64()))
switch ($Mode) {
  "foreground" { Write-Output "foregrounded" }
  "click" {
    $p0 = New-Object N3+POINT
    $null = [N3]::GetCursorPos([ref]$p0)
    $null = [N3]::SetCursorPos($X, $Y); Start-Sleep -Milliseconds 130
    [N3]::mouse_event(0x0002,0,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 80
    [N3]::mouse_event(0x0004,0,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 200
    $null = [N3]::SetCursorPos($p0.X, $p0.Y)
    Write-Output ("clicked " + $X + "," + $Y)
  }
  "wheel" {
    if (-not ($X -eq 0 -and $Y -eq 0)) { $null = [N3]::SetCursorPos($X, $Y); Start-Sleep -Milliseconds 150 }
    $delta = [int]-120; if ($Up) { $delta = 120 }
    for ($i=0; $i -lt $Notches; $i++) { [N3]::mouse_event(0x0800,0,0,$delta,[UIntPtr]::Zero); Start-Sleep -Milliseconds 120 }
    Write-Output ("wheel " + $Notches + " " + $(if($Up){"up"}else{"down"}))
  }
  "keys" { [System.Windows.Forms.SendKeys]::SendWait($Keys); Write-Output ("keys sent: " + $Keys) }
  "rect" {
    $rr = New-Object N3+RECT
    [void][N3]::GetWindowRect($h, [ref]$rr)
    Write-Output ("rect " + $rr.Left + "," + $rr.Top + " " + ($rr.Right - $rr.Left) + "x" + ($rr.Bottom - $rr.Top) + " minimized=" + [N3]::IsIconic($h))
  }
}
