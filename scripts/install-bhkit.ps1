param(
  [string]$SourceDir = "",
  [string]$TargetDir = "$env:LOCALAPPDATA\hermes\lib\bhkit",
  [string]$WorkDir = "",
  [switch]$GlobalHelpers,
  [string]$Version = "",
  [string]$ReleasesDir = "",
  [string]$CurrentFile = "",
  [string]$PythonExe = "",
  [int]$KeepReleases = 2,
  [string]$FlipTo = ""
)
$ErrorActionPreference = 'Stop'

# install-bhkit.ps1 -- ATOMIC deploy for bhkit (T-219a, D-017/D-019).
#
# Layout under <lib> (TargetDir's parent; default %LOCALAPPDATA%\hermes\lib):
#   bhkit\__init__.py            shim -- reads current.json, execs the release
#   bhkit\current.json           {"version","release_dir"} -- flipped ATOMICALLY
#   bhkit-releases\<version>\    release dir: bhkit\ package + manifest.json
#
# Flow: archive any legacy flat install -> build release dir + manifest ->
# stage current.json.staged -> CANDIDATE probe -> atomic flip (RenameFile/
# File.Replace with bounded backoff; on failure the old pointer is untouched)
# -> probe the ACTIVE release -> GC old releases (keep >= -KeepReleases,
# never GC a release with a live pid per the lease-DB registry).
# A release dir is READ-ONLY after the flip; current.json lives outside it.
#
# Rollback:  -FlipTo <version>   re-points current.json at an existing release
#            (skips the build; candidate probe still gates the flip).
# Reader contract: missing/invalid current.json -> shim raises ImportError,
#            probe exits non-zero, version pin raises VERSION_SKEW. There is
#            NO silent fallback to any release dir.

$RepoRoot = Split-Path $PSScriptRoot

if ([string]::IsNullOrWhiteSpace($SourceDir)) {
  $SourceDir = Join-Path $RepoRoot 'kit'
}
$SourceBhkit = Join-Path $SourceDir 'bhkit'
$InitFile = Join-Path $SourceBhkit '__init__.py'
if (-not (Test-Path -LiteralPath $InitFile -PathType Leaf)) {
  throw "SourceDir '$SourceDir' does not contain 'bhkit\__init__.py' (expected at '$InitFile')."
}

function Read-BhkitVersion([string]$pkgDir) {
  $init = Join-Path $pkgDir '__init__.py'
  $line = Select-String -LiteralPath $init -Pattern '__version__\s*=\s*["'']([^"'']+)["'']' | Select-Object -First 1
  if (-not $line) { throw "no __version__ found in '$init'." }
  return $line.Matches[0].Groups[1].Value
}

function Get-RelativePath([string]$fromDir, [string]$toPath) {
  $u1 = New-Object System.Uri(($fromDir.TrimEnd('\') + '\'))
  $u2 = New-Object System.Uri($toPath)
  $rel = [Uri]::UnescapeDataString($u1.MakeRelativeUri($u2).ToString())
  if ($rel -match ':') { return $toPath }  # different drive/scheme -> absolute
  return ($rel -replace '/', '\')
}

function Get-ActiveReleaseDir {
  if (-not (Test-Path -LiteralPath $CurrentFile -PathType Leaf)) { return $null }
  try {
    $cur = Get-Content -LiteralPath $CurrentFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $rd = [string]$cur.release_dir
    if (-not $rd) { return $null }
    if (-not [System.IO.Path]::IsPathRooted($rd)) {
      $rd = Join-Path (Split-Path $CurrentFile -Parent) $rd
    }
    return [System.IO.Path]::GetFullPath($rd)
  } catch { return $null }
}

function Write-ReleaseManifest([string]$releaseDir, [string]$ver) {
  # SKILL.LOCK-style manifest: path -> sha256 (sorted, __pycache__ excluded).
  $files = Get-ChildItem -LiteralPath $releaseDir -Recurse -File |
    Where-Object { $_.FullName -notmatch '\\__pycache__\\' -and $_.Name -ne 'manifest.json' } |
    Sort-Object FullName
  $list = @()
  $total = 0
  foreach ($f in $files) {
    $rel = $f.FullName.Substring($releaseDir.Length).TrimStart('\', '/') -replace '\\', '/'
    $sha = (Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    $list += [ordered]@{ path = $rel; bytes = $f.Length; sha256 = $sha }
    $total += $f.Length
  }
  $manifest = [ordered]@{
    name         = 'bhkit-release'
    version      = $ver
    created      = (Get-Date -Format 'yyyy-MM-dd')
    total_files  = $list.Count
    total_bytes  = $total
    files        = $list
  }
  $utf8 = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText((Join-Path $releaseDir 'manifest.json'),
    ($manifest | ConvertTo-Json -Depth 6), $utf8)
}

function Invoke-AtomicFlip([string]$staged, [string]$current) {
  # Write-then-rename within one directory: readers never see a torn file.
  # File.Replace (ReplaceFile API) is atomic on NTFS when the destination
  # exists; File.Move is atomic when it does not. A reader holding the file
  # open without delete-sharing yields IOException -> bounded backoff, then
  # FAIL WITHOUT FLIPPING (the old pointer stays valid).
  $backup = "$current.bak"
  foreach ($ms in @(100, 200, 400, 800, 1200, 1600, 2400, 3200)) {
    try {
      if (Test-Path -LiteralPath $current -PathType Leaf) {
        # ReplaceFile API: atomic on NTFS; $null backup arg throws
        # ArgumentException on .NET Framework, so keep a real backup.
        [System.IO.File]::Replace($staged, $current, $backup)
        Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
      } else {
        [System.IO.File]::Move($staged, $current)
      }
      return $true
    } catch [System.IO.IOException] {
      Start-Sleep -Milliseconds $ms
    } catch [System.UnauthorizedAccessException] {
      Start-Sleep -Milliseconds $ms
    }
  }
  return $false
}

function Invoke-Probe([string]$releaseDir, [string]$currentPath, [string]$label) {
  # NB: function-internal diagnostics go to Write-Host -- anything emitted via
  # Write-Output would join the return array and make even $false truthy.
  $probe = Join-Path $releaseDir 'bhkit\probe.py'
  if (-not (Test-Path -LiteralPath $probe -PathType Leaf)) {
    Write-Host "PROBE FAIL [$label]: probe.py missing at $probe"
    return $false
  }
  $out = & $script:PyExe $probe --release-dir $releaseDir --current $currentPath 2>&1
  foreach ($line in $out) { Write-Host "probe[$label]: $line" }
  return ($LASTEXITCODE -eq 0)
}

function Restore-PreviousState([bool]$initWasShim, $prevInit, $prevCur, [bool]$hadCur) {
  # Post-flip probe failed: put current.json and __init__.py back the way
  # they were BEFORE this run (atomic where possible; best effort otherwise).
  try {
    if ($hadCur) {
      $back = "$CurrentFile.rollback.$PID"
      [System.IO.File]::WriteAllText($back, $prevCur, (New-Object System.Text.UTF8Encoding($false)))
      if ([System.IO.File]::Exists($CurrentFile)) {
        [System.IO.File]::Replace($back, $CurrentFile, "$CurrentFile.bak")
        Remove-Item -LiteralPath "$CurrentFile.bak" -Force -ErrorAction SilentlyContinue
      } else {
        [System.IO.File]::Move($back, $CurrentFile)
      }
    } elseif (Test-Path -LiteralPath $CurrentFile -PathType Leaf) {
      Remove-Item -LiteralPath $CurrentFile -Force
    }
  } catch { Write-Host "rollback WARNING: could not restore current.json: $_" }
  if (-not $initWasShim -and $null -ne $prevInit) {
    try {
      [System.IO.File]::WriteAllText((Join-Path $TargetDir '__init__.py'),
        $prevInit, (New-Object System.Text.UTF8Encoding($false)))
    } catch { Write-Host "rollback WARNING: could not restore __init__.py: $_" }
  }
}

function Invoke-ReleaseGC([string]$activeVersion, [string]$leaseCli) {
  # Keep >= $KeepReleases release dirs; the ACTIVE release and any release
  # with a LIVE registered pid are never removed (D-019).
  $dirs = @(Get-ChildItem -LiteralPath $ReleasesDir -Directory | Sort-Object CreationTime)
  while ($dirs.Count -gt $KeepReleases) {
    $removed = $false
    foreach ($d in $dirs) {
      if ($dirs.Count -le $KeepReleases) { break }
      if ($d.Name -eq $activeVersion) { continue }
      $inUse = $false
      if ($leaseCli) {
        & $script:PyExe $leaseCli release-in-use $d.FullName | Out-Null
        if ($LASTEXITCODE -eq 0) { $inUse = $true }
      }
      if ($inUse) {
        Write-Host "keep release $($d.Name) -- live pid per registry"
        continue
      }
      Remove-Item -LiteralPath $d.FullName -Recurse -Force
      Write-Host "gc'd release $($d.Name) (no live pid, $($dirs.Count) -> $($dirs.Count - 1) releases)"
      $dirs = @($dirs | Where-Object { $_.FullName -ne $d.FullName })
      $removed = $true
      break
    }
    if (-not $removed) { break }  # nothing GC-safe left; floor/liveness respected
  }
}

# --- resolve layout -------------------------------------------------------------
$LibDir = Split-Path $TargetDir -Parent
if ([string]::IsNullOrWhiteSpace($ReleasesDir)) {
  $ReleasesDir = Join-Path $LibDir 'bhkit-releases'
}
if ([string]::IsNullOrWhiteSpace($CurrentFile)) {
  $CurrentFile = Join-Path $TargetDir 'current.json'
}
if ($FlipTo) { $Version = $FlipTo }
if (-not $Version) { $Version = Read-BhkitVersion $SourceBhkit }
$ReleaseDir = Join-Path $ReleasesDir $Version

# Python for probe + registry checks (param > BH_PYTHON > PATH). No python ->
# refuse BEFORE mutating anything: a deploy mechanism that cannot verify is
# worse than no deploy.
if (-not $PythonExe -and $env:BH_PYTHON -and (Test-Path $env:BH_PYTHON)) {
  $PythonExe = $env:BH_PYTHON
}
if (-not $PythonExe) {
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd) { $PythonExe = $cmd.Source }
}
if (-not $PythonExe) {
  throw "no python found (set -PythonExe or BH_PYTHON) -- probe/registry steps are mandatory."
}
$script:PyExe = $PythonExe
Write-Output "deploying bhkit $Version -> $ReleaseDir (lib: $LibDir, python: $PythonExe)"

# --- snapshot previous state (for rollback) ------------------------------------
$InitPath = Join-Path $TargetDir '__init__.py'
$hadInit = Test-Path -LiteralPath $InitPath -PathType Leaf
$prevInitContent = $null
$initWasShim = $false
if ($hadInit) {
  $prevInitContent = Get-Content -LiteralPath $InitPath -Raw -Encoding UTF8
  $initWasShim = ($prevInitContent -match 'bhkit shim')
}
$hadCurrent = Test-Path -LiteralPath $CurrentFile -PathType Leaf
$prevCurrentContent = $null
if ($hadCurrent) {
  $prevCurrentContent = Get-Content -LiteralPath $CurrentFile -Raw -Encoding UTF8
}

foreach ($d in @($LibDir, $ReleasesDir, $TargetDir)) {
  if (-not (Test-Path -LiteralPath $d)) {
    $null = New-Item -ItemType Directory -Path $d -Force
  }
}

# --- 1. archive a legacy flat install as a proper release -----------------------
if ($hadInit -and -not $initWasShim) {
  $oldVer = Read-BhkitVersion $TargetDir
  $archive = Join-Path $ReleasesDir $oldVer
  if (-not (Test-Path -LiteralPath $archive)) {
    $null = New-Item -ItemType Directory -Path (Join-Path $archive 'bhkit') -Force
    $old = Get-ChildItem -LiteralPath $TargetDir -Recurse -File |
      Where-Object { $_.FullName -notmatch '\\__pycache__\\' -and
                     $_.Name -notmatch '^current\.json' -and
                     $_.Name -ne 'manifest.json' }
    foreach ($f in $old) {
      $rel = $f.FullName.Substring($TargetDir.Length).TrimStart('\', '/')
      Copy-Item -LiteralPath $f.FullName -Destination (Join-Path (Join-Path $archive 'bhkit') $rel) -Force
    }
    Write-ReleaseManifest $archive $oldVer
    Write-Output "archived legacy install as release $oldVer"
  }
}

# --- 2. build the release dir ---------------------------------------------------
if ($FlipTo) {
  if (-not (Test-Path -LiteralPath (Join-Path $ReleaseDir 'bhkit\__init__.py') -PathType Leaf)) {
    throw "-FlipTo: release '$Version' not found at '$ReleaseDir'."
  }
  Write-Output "flip-only mode: reusing existing release $Version"
} else {
  $activeDir = Get-ActiveReleaseDir
  if (Test-Path -LiteralPath $ReleaseDir) {
    if ($activeDir -and ([System.IO.Path]::GetFullPath($ReleaseDir) -eq $activeDir)) {
      throw "release $Version is ACTIVE -- refusing to rebuild live code (bump __version__ or use -FlipTo)."
    }
    Remove-Item -LiteralPath $ReleaseDir -Recurse -Force
    Write-Output "rebuilt stale candidate $Version"
  }
  $null = New-Item -ItemType Directory -Path (Join-Path $ReleaseDir 'bhkit') -Force
  $files = Get-ChildItem -LiteralPath $SourceBhkit -Recurse -File |
    Where-Object { $_.FullName -notmatch '\\__pycache__\\' }
  $count = 0
  foreach ($f in $files) {
    $rel = $f.FullName.Substring($SourceBhkit.Length).TrimStart('\', '/')
    $dest = Join-Path (Join-Path $ReleaseDir 'bhkit') $rel
    $destDir = Split-Path $dest
    if (-not (Test-Path -LiteralPath $destDir)) {
      $null = New-Item -ItemType Directory -Path $destDir -Force
    }
    Copy-Item -LiteralPath $f.FullName -Destination $dest -Force
    $count++
  }
  Write-ReleaseManifest $ReleaseDir $Version
  Write-Output "built release $Version ($count files + manifest) at $ReleaseDir"
}

# --- 3. stage current.json.staged + CANDIDATE probe -----------------------------
$staged = "$CurrentFile.staged"
$relPointer = Get-RelativePath (Split-Path $CurrentFile -Parent) $ReleaseDir
$curObj = [ordered]@{
  schema      = 1
  version     = $Version
  release_dir = $relPointer
  flipped_at  = (Get-Date -Format 'o')
  flipped_by  = 'install-bhkit.ps1'
}
[System.IO.File]::WriteAllText($staged, ($curObj | ConvertTo-Json -Depth 4),
  (New-Object System.Text.UTF8Encoding($false)))
Write-Output "staged candidate pointer -> $relPointer"

if (-not (Invoke-Probe $ReleaseDir $staged 'candidate')) {
  Remove-Item -LiteralPath $staged -Force -ErrorAction SilentlyContinue
  throw "CANDIDATE PROBE FAILED for $Version -- current.json NOT flipped."
}

# --- 4. flip (atomic; bounded backoff; never leave a torn pointer) --------------
$SHIM = @'
"""bhkit shim -- resolves the active release via current.json (T-219a).

Written by install-bhkit.ps1; do not edit. Reads <this dir>/current.json,
points __path__ at that release's bhkit/ package and execs its real
__init__.py. Missing/invalid current.json or a missing release dir ->
ImportError: the reader REFUSES -- there is no silent fallback to any
release dir.
"""
import json, os
_here = os.path.dirname(os.path.abspath(__file__))
_cur = os.path.join(_here, "current.json")
try:
    with open(_cur, encoding="utf-8") as _f:
        _info = json.load(_f)
    _rel = _info["release_dir"]
    _rd = _rel if os.path.isabs(_rel) else os.path.normpath(
        os.path.join(_here, _rel))
    _init = os.path.join(_rd, "bhkit", "__init__.py")
    if not os.path.isfile(_init):
        raise ImportError("release __init__ missing: %s" % _init)
except Exception as _e:
    raise ImportError(
        "bhkit shim: cannot resolve active release via %s: %s" % (_cur, _e))
__path__ = [os.path.join(_rd, "bhkit")]
__file__ = _init
with open(_init, "rb") as _f:
    exec(compile(_f.read(), _init, "exec"), globals())
'@

if (-not $initWasShim) {
  [System.IO.File]::WriteAllText($InitPath, $SHIM, (New-Object System.Text.UTF8Encoding($false)))
  Write-Output "wrote shim __init__.py"
}
if (-not (Invoke-AtomicFlip $staged $CurrentFile)) {
  # The pointer was NOT flipped -- staged file left for diagnosis; state unchanged.
  if (-not $initWasShim -and $null -ne $prevInitContent) {
    [System.IO.File]::WriteAllText($InitPath, $prevInitContent, (New-Object System.Text.UTF8Encoding($false)))
  }
  throw "atomic flip FAILED (reader held current.json open) -- deploy aborted, previous pointer intact."
}
Write-Output "flipped current.json -> $Version"

# --- 5. probe the ACTIVE release (post-flip verification) -----------------------
if (-not (Invoke-Probe $ReleaseDir $CurrentFile 'active')) {
  Restore-PreviousState $initWasShim $prevInitContent $prevCurrentContent $hadCurrent
  throw "POST-FLIP PROBE FAILED -- rolled current.json back to the previous release."
}
Write-Output "active release verified: $Version"

# --- 6. clean stale flat-package files + GC old releases ------------------------
if ($hadInit -and -not $initWasShim) {
  Get-ChildItem -LiteralPath $TargetDir -Recurse -File |
    Where-Object { $_.Name -ne '__init__.py' -and $_.FullName -ne $CurrentFile -and
                   $_.Name -notmatch '^current\.json' } |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue }
  Get-ChildItem -LiteralPath $TargetDir -Directory -Filter '__pycache__' -Recurse -ErrorAction SilentlyContinue |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
  Write-Output "removed stale flat-package files from $TargetDir"
}
$leaseCli = Join-Path $ReleaseDir 'bhkit\lease.py'
if (-not (Test-Path -LiteralPath $leaseCli -PathType Leaf)) { $leaseCli = $null }
Invoke-ReleaseGC $Version $leaseCli
Remove-Item -LiteralPath $staged -Force -ErrorAction SilentlyContinue
Write-Output "deployed $Version OK"

# --- unchanged bootstrap seeding (-WorkDir / -GlobalHelpers) --------------------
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

# T-208: global browser_exec bootstrap seed -- written next to the lib dir so the
# Hermes browser_exec tool can seed EVERY new session workspace with it (patch
# _workspace_dir / _seed_agent_helpers in tools/browser_use_cli.py).
if ($GlobalHelpers) {
  $TemplatePath = Join-Path $RepoRoot 'bootstrap\agent_helpers_template.py'
  if (-not (Test-Path -LiteralPath $TemplatePath -PathType Leaf)) {
    throw "Template not found at '$TemplatePath'."
  }
  $content = Get-Content -LiteralPath $TemplatePath -Raw -Encoding UTF8
  $destPath = Join-Path $LibDir 'agent_helpers.py'
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText($destPath, $content, $utf8NoBom)
  Write-Output "wrote $destPath (global browser_exec bootstrap seed)"
}
