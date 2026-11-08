param(
  [string]$Out = "$env:LOCALAPPDATA\hermes\cache\scratch\screen.png",
  [int]$X = -9999, [int]$Y = -9999, [int]$W = 0, [int]$H = 0
)
# Capture screen to PNG (full virtual screen by default; optional region -X -Y -W -H).
# Dung cho vision_analyze (model doc duoc anh PNG).
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$vs = [System.Windows.Forms.SystemInformation]::VirtualScreen
if ($X -eq -9999) { $X = $vs.X }
if ($Y -eq -9999) { $Y = $vs.Y }
if ($W -le 0) { $W = $vs.Width }
if ($H -le 0) { $H = $vs.Height }
$bmp = New-Object System.Drawing.Bitmap($W, $H)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($X, $Y, 0, 0, $bmp.Size)
$bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
Write-Output ("saved " + $Out + " " + $W + "x" + $H + " @" + $X + "," + $Y)
