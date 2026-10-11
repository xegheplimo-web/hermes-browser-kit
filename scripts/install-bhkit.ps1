param(
  [string]$SourceDir = "",
  [string]$TargetDir = "$env:LOCALAPPDATA\hermes\lib\bhkit",
  [string]$WorkDir = "",
  [switch]$GlobalHelpers
)
$ErrorActionPreference = 'Stop'

# Repo root: scripts/ lives at <repo>/scripts.
$RepoRoot = Split-Path $PSScriptRoot

if ([string]::IsNullOrWhiteSpace($SourceDir)) {
  $SourceDir = Join-Path $RepoRoot 'kit'
}

# Validate source contains bhkit\__init__.py.
$InitFile = Join-Path $SourceDir 'bhkit\__init__.py'
if (-not (Test-Path -LiteralPath $InitFile -PathType Leaf)) {
  throw "SourceDir '$SourceDir' does not contain 'bhkit\__init__.py' (expected at '$InitFile')."
}

$SourceBhkit = Join-Path $SourceDir 'bhkit'
if (-not (Test-Path -LiteralPath $TargetDir)) {
  $null = New-Item -ItemType Directory -Path $TargetDir -Force
}

$files = Get-ChildItem -LiteralPath $SourceBhkit -Recurse -File |
  Where-Object { $_.FullName -notmatch '\\__pycache__\\' }
$count = 0
foreach ($f in $files) {
  $rel = $f.FullName.Substring($SourceBhkit.Length).TrimStart('\', '/')
  $dest = Join-Path $TargetDir $rel
  $destDir = Split-Path $dest
  if (-not (Test-Path -LiteralPath $destDir)) {
    $null = New-Item -ItemType Directory -Path $destDir -Force
  }
  Copy-Item -LiteralPath $f.FullName -Destination $dest -Force
  Write-Output "copied $rel"
  $count++
}
Write-Output "installed $count file(s) to $TargetDir"

if (-not [string]::IsNullOrWhiteSpace($WorkDir)) {
  if (-not (Test-Path -LiteralPath $WorkDir)) {
    $null = New-Item -ItemType Directory -Path $WorkDir -Force
  }
  $TemplatePath = Join-Path $RepoRoot 'bootstrap\agent_helpers_template.py'
  if (-not (Test-Path -LiteralPath $TemplatePath -PathType Leaf)) {
    throw "Template not found at '$TemplatePath'."
  }
  # Read template as raw text (single source of truth) and write UTF-8 WITHOUT BOM.
  $content = Get-Content -LiteralPath $TemplatePath -Raw -Encoding UTF8
  $destPath = Join-Path $WorkDir 'agent_helpers.py'
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText($destPath, $content, $utf8NoBom)
  Write-Output "wrote $destPath"
}

# T-208: global browser_exec bootstrap seed — written next to the lib dir so the
# Hermes browser_exec tool can seed EVERY new session workspace with it (patch
# _workspace_dir / _seed_agent_helpers in tools/browser_use_cli.py).
if ($GlobalHelpers) {
  $TemplatePath = Join-Path $RepoRoot 'bootstrap\agent_helpers_template.py'
  if (-not (Test-Path -LiteralPath $TemplatePath -PathType Leaf)) {
    throw "Template not found at '$TemplatePath'."
  }
  $LibDir = Split-Path $TargetDir -Parent
  if (-not (Test-Path -LiteralPath $LibDir)) {
    $null = New-Item -ItemType Directory -Path $LibDir -Force
  }
  $content = Get-Content -LiteralPath $TemplatePath -Raw -Encoding UTF8
  $destPath = Join-Path $LibDir 'agent_helpers.py'
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText($destPath, $content, $utf8NoBom)
  Write-Output "wrote $destPath (global browser_exec bootstrap seed)"
}
