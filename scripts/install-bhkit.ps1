param(
  [ValidateSet('Build', 'MigrateLegacy', 'Rollback', 'RehearseRollback')]
  [string]$Mode = 'Build',
  [string]$SourceDir = "",
  [string]$TargetDir = "$env:LOCALAPPDATA\hermes\lib\bhkit",
  [string]$WorkDir = "",
  [switch]$GlobalHelpers,
  [string]$Version = "",
  [string]$ReleasesDir = "",
  [string]$CurrentFile = "",
  [string]$PythonExe = "",
  [int]$KeepReleases = 2,
  [string]$FlipTo = "",
  [switch]$AllowDirty,
  [switch]$AllowAllFiles,
  [string]$ExpectedHash = "",
  [string]$LegacyId = "",
  [string]$ReleaseId = "",
  [switch]$Force,
  [switch]$AllowModuleLoss,
  [switch]$AllowSchemaDowngrade
)
$ErrorActionPreference = 'Stop'

# install-bhkit.ps1 -- ATOMIC deploy for bhkit (T-226, D-052; supersedes the
# T-219a version-based mechanism).
#
# Release identity = CONTENT HASH; version is only a label:
#   <lib>\bhkit\__init__.py                 shim -- reads current.json
#   <lib>\bhkit\current.json                {"version","release_id","release_dir",...}
#   <lib>\bhkit-releases\<v>+<h8>\          built release (h8 = tree_hash[:8])
#   <lib>\bhkit-releases\<v>+legacy.<h8>\   flat install archived by MigrateLegacy
#   <lib>\bhkit-pins.json                   provenance pins, atomic writes
#   <lib>\bhkit.pre-shim-<ts>\              the old flat dir, renamed -- KEPT forever
#
# Three explicit modes:
#   Build          seal + pin a release, flip current.json, probe, GC
#   MigrateLegacy  archive the flat install (COPY only -- never builds)
#   Rollback       re-point current.json at a pinned, re-hashed release
#   RehearseRollback  dry-run Rollback on a temp copy; live root hash-checked
# -FlipTo <id> is the backward-compatible alias for -Mode Rollback -ReleaseId.
#
# What Rollback guarantees (T-256): a code flip to a PINNED, hash-verified
# release -- nothing more. It does NOT guarantee API-surface compatibility:
# a target missing required modules is reported DEGRADED (and refused unless
# -AllowModuleLoss), and a target whose lease.py declares an older
# SCHEMA_VERSION than the live lease DB is refused unless
# -AllowSchemaDowngrade.
#
# INVARIANTS (D-052, T-245b):
#   * a sealed release dir is IMMUTABLE -- never rewritten; the GC path
#     refuses active / previous / pinned / in-use releases (and fails
#     closed when lease.py is absent) and only ever RENAMES a collectable
#     one into <releases>\.gc\ -- never deletes it in place;
#   * every deletion lives inside Remove-Staging (release dirs reach it
#     only as aged .gc quarantine entries via Invoke-QuarantinePurge);
#   * during MigrateLegacy at least two hash-verified copies exist at all
#     times (staging/release + pre-shim).
#
# Reader contract is unchanged: missing/invalid current.json -> shim raises
# ImportError, probe exits non-zero, version pin raises VERSION_SKEW. There
# is NO silent fallback to any release dir.

$RepoRoot = Split-Path $PSScriptRoot

# T-256 module-surface floor: the bhkit LIBRARY modules every release is
# expected to provide. lease.py and probe.py are deliberately NOT in the
# floor -- they are deploy-infra sealed into Build releases (a release
# manifest covers them there), while legacy flat archives legitimately lack
# them and the installer-owned probes + fail-closed GC already cover those
# roles. The floor is the runtime contract a consumer actually imports.
$script:RequiredModules = @(
  'action_guard', 'core', 'intercept', 'observe', 'ops', 'runtime',
  'selftest', 'session')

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

function Get-CanonicalPath([string]$path) {
  # Canonical (long-form) absolute path. Get-ChildItem always returns long names,
  # so a caller-supplied 8.3 path (CI temp dirs look like C:\Users\RUNNER~1\...)
  # makes every FullName.Substring(root.Length) offset wrong and files silently
  # drop out of the copy/hash sets. Resolve once, then compare like with like.
  $item = Get-Item -LiteralPath $path -ErrorAction Stop
  return $item.FullName.TrimEnd('\', '/')
}

function Test-IsRootArtifact([string]$rootFullName, [System.IO.FileInfo]$file) {
  # true only for <root>/manifest.json -- nested manifests belong to extensions and must be kept
  $rel = $file.FullName.Substring($rootFullName.TrimEnd('\','/').Length).TrimStart('\','/') -replace '\\','/'
  return ($rel -eq 'manifest.json')
}

function Get-SourceFiles([string]$srcPkg, [switch]$AllFiles, [switch]$AllowUnverified) {
  # Candidate files for a Build/Migrate copy. -AllFiles forces a plain
  # recursive disk listing (MigrateLegacy archives the LIVE flat install
  # byte-for-byte -- git tracking is irrelevant there and ls-files would
  # drop live modules). Otherwise, inside a git work tree only tracked
  # files are enumerated (git ls-files -- gitignored and untracked bytes
  # never reach a sealed release); a work tree whose tracked list is empty
  # or cannot be verified is REFUSED unless -AllowUnverified (unverifiable
  # => refuse, the same rule the rest of the installer follows). Outside a
  # work tree fall back to the disk listing and warn that ignored files
  # may leak in.
  if ($AllFiles) {
    return @(Get-ChildItem -LiteralPath $srcPkg -Recurse -File)
  }
  # Canonicalize once: callers may pass an 8.3 path (CI temp dirs look like
  # C:\Users\RUNNER~1\...) while git reports the toplevel in long form --
  # mixing spellings makes the ls-files prefix and the per-file checks
  # silently miss every file.
  try { $srcPkg = Get-CanonicalPath $srcPkg } catch { }
  $top = $null
  if (Get-Command git -ErrorAction SilentlyContinue) {
    # native stderr under $ErrorActionPreference='Stop' throws
    # NativeCommandError (PS 5.1) -- a failed rev-parse means 'not a work
    # tree', not a script abort (see Invoke-Probe).
    try {
      $top = & git -C $srcPkg rev-parse --show-toplevel 2>$null
    } catch { $top = $null }
    if ($LASTEXITCODE -ne 0 -or -not $top) { $top = $null }
  }
  $files = $null
  if ($top) {
    try { $top = Get-CanonicalPath "$top".Trim() } catch {
      $top = [System.IO.Path]::GetFullPath(("$top".Trim() -replace '/', '\')).TrimEnd('\', '/')
    }
    $prefix = (Get-RelativePath $top $srcPkg.TrimEnd('\', '/')) -replace '\\', '/'
    if (-not $prefix) { $prefix = '.' }
    # ls-files -z emits raw UTF-8 paths, but PS 5.1 decodes native stdout
    # with the console code page -- non-ASCII names come back garbled and
    # Test-Path would silently drop them. Read the stream ourselves with
    # an explicit UTF-8 encoding instead.
    try {
      $psi = New-Object System.Diagnostics.ProcessStartInfo
      $psi.FileName = 'git'
      $psi.Arguments = '-C "' + $top + '" ls-files -z -- "' + $prefix + '"'
      $psi.RedirectStandardOutput = $true
      $psi.RedirectStandardError = $true
      $psi.UseShellExecute = $false
      $psi.StandardOutputEncoding = New-Object System.Text.UTF8Encoding($false)
      $p = [System.Diagnostics.Process]::Start($psi)
      $raw = $p.StandardOutput.ReadToEnd()
      $null = $p.StandardError.ReadToEnd()
      $p.WaitForExit()
      $exit = $p.ExitCode
      $p.Dispose()
      if ($exit -eq 0) {
        $files = @()
        foreach ($pth in ($raw -split "`0")) {
          if (-not $pth) { continue }
          $full = Join-Path $top ($pth -replace '/', '\')
          if (Test-Path -LiteralPath $full -PathType Leaf) {
            $files += Get-Item -LiteralPath $full
          }
        }
        # an empty tracked list inside a work tree is unverifiable, not
        # 'nothing to seal' -- treat it like a failed ls-files
        if ($files.Count -eq 0) { $files = $null }
      }
    } catch { $files = $null }
  }
  if ($null -eq $files) {
    if ($top -and -not $AllowUnverified) {
      throw "refusing to build: '$srcPkg' is inside a git work tree but its tracked file list could not be verified (git ls-files failed or matched no files) -- pass -AllowAllFiles to override."
    }
    if ($top) {
      Write-Warning "source is inside a git work tree but tracked-file verification failed -- -AllowAllFiles copies ALL files (gitignored files may be included)"
    } else {
      Write-Warning "source is not a git work tree -- copying all files (gitignored files may be included)"
    }
    $files = @(Get-ChildItem -LiteralPath $srcPkg -Recurse -File)
  }
  return $files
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

function Get-ActiveReleaseId {
  if (-not (Test-Path -LiteralPath $CurrentFile -PathType Leaf)) { return $null }
  try {
    $rid = [string]((Get-Content -LiteralPath $CurrentFile -Raw -Encoding UTF8 | ConvertFrom-Json).release_id)
    if (-not $rid) { return $null }
    return $rid
  } catch { return $null }
}

function Get-Sha256Hex([string]$path) {
  # SHA-256 through .NET instead of Get-FileHash: that cmdlet ships in
  # Microsoft.PowerShell.Utility and is NOT resolvable on every host (CI runners
  # whose PSModulePath omits it), where every hash step aborted with
  # "Get-FileHash is not recognized". Hashing must not depend on module autoload.
  $sha = [System.Security.Cryptography.SHA256]::Create()
  $fs = [System.IO.File]::OpenRead($path)
  try { $bytes = $sha.ComputeHash($fs) } finally { $fs.Dispose(); $sha.Dispose() }
  return ([System.BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
}

function Get-TreeHashDiff([string]$srcPkg, [string]$dstPkg) {
  # Human-readable drift report: up to 10 entries of
  #   only-in-source / only-in-staging / differs (+ sizes)
  # appended to the staging hash drift error.
  $src = @{}
  $dst = @{}
  foreach ($f in @(Get-ChildItem -LiteralPath $srcPkg -Recurse -File)) {
    $rel = (Get-RelativePath $srcPkg $f.FullName).Replace([char]92, [char]47)
    if (($rel -split '/') -contains '__pycache__') { continue }
    if ($f.Name.ToLowerInvariant().EndsWith('.pyc')) { continue }
    if (Test-IsRootArtifact $srcPkg $f) { continue }
    $src[$rel] = $f
  }
  foreach ($f in @(Get-ChildItem -LiteralPath $dstPkg -Recurse -File)) {
    $rel = (Get-RelativePath $dstPkg $f.FullName).Replace([char]92, [char]47)
    $dst[$rel] = $f
  }
  $lines = @()
  foreach ($k in ($src.Keys | Sort-Object)) {
    if (-not $dst.ContainsKey($k)) { $lines += "  only-in-source: $k"; continue }
    $a = Get-Sha256Hex $src[$k].FullName
    $b = Get-Sha256Hex $dst[$k].FullName
    if ($a -ne $b) {
      $lines += "  differs: $k ($($src[$k].Length) vs $($dst[$k].Length) bytes)"
    }
  }
  foreach ($k in ($dst.Keys | Sort-Object)) {
    if (-not $src.ContainsKey($k)) { $lines += "  only-in-staging: $k" }
  }
  if ($lines.Count -eq 0) { return "" }
  $shown = @($lines | Select-Object -First 10)
  $more = if ($lines.Count -gt 10) { "`n  ... $($lines.Count - 10) more" } else { "" }
  return "`n" + ($shown -join "`n") + $more
}

function Get-TreeHash([string]$packageDir, [System.IO.FileInfo[]]$files = $null) {
  # CANONICAL tree hash (D-052). $packageDir is the bhkit package dir
  # (<release>\bhkit for a release, <TargetDir> for a flat install).
  #   * walk the package dir (or hash the given $files -- used so the source
  #     identity matches exactly what Copy-PackageFiles will seal); skip
  #     __pycache__/ components, *.pyc files and the ROOT manifest.json
  #     (nested manifests are content and are hashed);
  #   * one line per file: "<relpath> <sha256>" -- relpath relative to the
  #     package dir with '/' separators, sha256 lowercase hex of file bytes;
  #   * sort lines by path (ordinal), join with '\n', hash the UTF-8 bytes.
  # Always recomputed from disk -- a manifest alone never vouches for content.
  if (-not (Test-Path -LiteralPath $packageDir -PathType Container)) {
    throw "tree hash: package dir missing: '$packageDir'."
  }
  $root = Get-CanonicalPath $packageDir
  if ($null -eq $files) { $files = @(Get-ChildItem -LiteralPath $root -Recurse -File) }
  $byPath = @{}
  foreach ($f in $files) {
    $rel = $f.FullName.Substring($root.Length).TrimStart('\', '/') -replace '\\', '/'
    if (($rel -split '/') -contains '__pycache__') { continue }
    if ((Test-IsRootArtifact $root $f) -or $f.Name.ToLowerInvariant().EndsWith('.pyc')) { continue }
    $byPath[$rel] = Get-Sha256Hex $f.FullName
  }
  $paths = @($byPath.Keys)
  [Array]::Sort($paths, [System.StringComparer]::Ordinal)
  $lines = foreach ($p in $paths) { "$p $($byPath[$p])" }
  $sha = [System.Security.Cryptography.SHA256]::Create()
  $bytes = [System.Text.Encoding]::UTF8.GetBytes(($lines -join "`n"))
  -join ($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString('x2') })
}

function Write-ReleaseManifest([string]$releaseDir, [string]$ver, [string]$releaseId, [string]$treeHash) {
  # SKILL.LOCK-style manifest: path -> sha256 (sorted, __pycache__ excluded).
  $releaseDir = Get-CanonicalPath $releaseDir
  $files = Get-ChildItem -LiteralPath $releaseDir -Recurse -File |
    Where-Object { $_.FullName -notmatch '\\__pycache__\\' -and -not (Test-IsRootArtifact $releaseDir $_) } |
    Sort-Object FullName
  $list = @()
  $total = 0
  foreach ($f in $files) {
    $rel = $f.FullName.Substring($releaseDir.Length).TrimStart('\', '/') -replace '\\', '/'
    $sha = Get-Sha256Hex $f.FullName
    $list += [ordered]@{ path = $rel; bytes = $f.Length; sha256 = $sha }
    $total += $f.Length
  }
  $manifest = [ordered]@{
    name         = 'bhkit-release'
    version      = $ver
    release_id   = $releaseId
    tree_hash    = $treeHash
    created      = (Get-Date -Format 'yyyy-MM-dd')
    total_files  = $list.Count
    total_bytes  = $total
    files        = $list
  }
  $utf8 = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText((Join-Path $releaseDir 'manifest.json'),
    ($manifest | ConvertTo-Json -Depth 6), $utf8)
}

function Remove-Staging([string]$path) {
  # The ONLY place installer scratch artifacts may be deleted: .staging-*
  # dirs, *.staged pointers, *.bak backups, tmp pin files, and aged entries
  # inside the .gc quarantine (via Invoke-QuarantinePurge). Never live
  # release content, never flat-install content.
  if (Test-Path -LiteralPath $path) {
    Remove-Item -LiteralPath $path -Recurse -Force
  }
}

function Quarantine-Release([string]$dir) {
  # T-245b: a collectable release dir is NEVER deleted in place -- it is
  # renamed into <releases>\.gc\<name>-<yyyyMMddTHHmmssZ> on the SAME
  # volume. On NTFS the rename itself fails while any handle (cwd, open
  # file, mmap) is live inside the tree, so the move is a kernel-level
  # liveness proof on top of the lease.py verdict. Every failure keeps
  # the dir exactly where it is; nothing is ever copy-then-deleted.
  # Returns @{ moved; dest; reason }.
  $result = [pscustomobject]@{ moved = $false; dest = $null; reason = $null }
  if (-not (Test-Path -LiteralPath $dir -PathType Container)) {
    $result.reason = 'source-missing'
    return $result
  }
  $parent = Split-Path $dir -Parent
  $gcRoot = Join-Path $parent '.gc'
  # release names may contain '+' (e.g. 0.5.0+abc123) which the .gc purge
  # regex rejects -- map every unsafe char to '-' so quarantined names
  # always stay purgeable.
  $safe = ($dir | Split-Path -Leaf) -replace '[^A-Za-z0-9._-]', '-'
  $stamp = [DateTime]::UtcNow.ToString(
    'yyyyMMdd''T''HHmmss''Z''', [Globalization.CultureInfo]::InvariantCulture)
  $dst = Join-Path $gcRoot "$safe-$stamp"
  # Same-volume proof: compare volume roots of source and of the .gc
  # PARENT (resolved through a reparse point, so a junctioned .gc on
  # another volume reads as cross-volume). Directory.Move would throw
  # anyway -- this just names the reason 'cross-volume' instead of
  # 'rename-failed'.
  $dstParent = $parent
  $gcItem = Get-Item -LiteralPath $gcRoot -Force -ErrorAction SilentlyContinue
  if ($gcItem -and $gcItem.LinkType) {
    $t = @($gcItem.Target) | Select-Object -First 1
    if ($t) { $dstParent = [System.IO.Path]::GetFullPath($t) }
  }
  $srcRoot = [System.IO.Path]::GetPathRoot(
    [System.IO.Path]::GetFullPath($dir))
  $dstRoot = [System.IO.Path]::GetPathRoot(
    [System.IO.Path]::GetFullPath($dstParent))
  if (-not $srcRoot -or -not $dstRoot -or $srcRoot -ne $dstRoot) {
    $result.reason = 'cross-volume'
    return $result
  }
  try {
    $null = [System.IO.Directory]::CreateDirectory($gcRoot)
    if (Test-Path -LiteralPath $dst -PathType Container) {
      $result.reason = 'dest-exists'
      return $result
    }
    [System.IO.Directory]::Move($dir, $dst)
    $result.moved = $true
    $result.dest = $dst
    # The rename PRESERVES LastWriteTimeUtc: restamp it or a release already
    # older than the 7-day purge window lands in .gc instantly purgable --
    # the review window would never exist for exactly the entries most
    # likely to need it (T-252). A failed restamp still counts as moved,
    # but the reason says the window is not guaranteed for this entry.
    try {
      (Get-Item -LiteralPath $dst -Force).LastWriteTimeUtc = [DateTime]::UtcNow
    } catch {
      $result.reason = 'timestamp-failed'
      Write-Warning "quarantine: could not restamp LastWriteTimeUtc on '$dst' -- the 7-day purge window is not guaranteed: $($_.Exception.Message)"
    }
  } catch {
    $result.reason = "rename-failed: $($_.Exception.Message)"
  }
  return $result
}

function Remove-Release([string]$dir) {
  # DEPRECATED (T-245b): sealed release dirs are quarantined by rename,
  # never deleted in place. Kept only so stale callers still get the safe
  # behaviour plus a warning.
  Write-Warning "Remove-Release is deprecated -- quarantining '$dir' instead of deleting."
  return (Quarantine-Release $dir)
}

function Invoke-QuarantinePurge {
  # T-245b: the ONLY place quarantined release content is really deleted.
  # Runs BEFORE GC on every Build; deletes entries inside
  # <releases>\.gc\ whose names match '<safe>-<yyyyMMddTHHmmssZ>' AND
  # whose LastWriteTimeUtc is older than 7 days. Anything else is left
  # alone (bad names warn). Deletion itself goes through Remove-Staging.
  # Returns the number of entries purged; failures warn, never block GC.
  $purged = 0
  $gcRoot = Join-Path $ReleasesDir '.gc'
  if (-not (Test-Path -LiteralPath $gcRoot -PathType Container)) {
    return 0
  }
  $cutoff = [DateTime]::UtcNow.AddDays(-7)
  foreach ($e in @(Get-ChildItem -LiteralPath $gcRoot -Force)) {
    if ($e.Name -notmatch '^[A-Za-z0-9._-]+-\d{8}T\d{6}Z$') {
      Write-Warning "quarantine purge: skipping '$($e.Name)' -- name does not match '<release>-<yyyyMMddTHHmmssZ>'"
      continue
    }
    if ($e.LastWriteTimeUtc -ge $cutoff) { continue }
    try {
      Remove-Staging $e.FullName
      $purged++
    } catch {
      Write-Warning "quarantine purge: could not remove '$($e.FullName)': $($_.Exception.Message)"
    }
  }
  return $purged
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
        Remove-Staging $backup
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

function Invoke-FaultPoint([string]$name) {
  # TEST-ONLY. BHKIT_TEST_FAULT_AFTER=<name> makes the installer fail hard
  # at a named point to exercise crash recovery. No effect when unset.
  if ($env:BHKIT_TEST_FAULT_AFTER -eq $name) {
    throw "fault injection at '$name' (BHKIT_TEST_FAULT_AFTER)"
  }
}

function Invoke-Probe([string]$releaseDir, [string]$currentPath, [string]$label) {
  # NB: function-internal diagnostics go to Write-Host -- anything emitted via
  # Write-Output would join the return array and make even $false truthy.
  $probe = Join-Path $releaseDir 'bhkit\probe.py'
  if (-not (Test-Path -LiteralPath $probe -PathType Leaf)) {
    Write-Host "PROBE FAIL [$label]: probe.py missing at $probe"
    return $false
  }
  # Merge stderr and keep going: with $ErrorActionPreference='Stop', any native
  # stderr line throws NativeCommandError whose message is only the FIRST line of
  # the child's traceback -- which is why a CI crash printed 'Traceback (most
  # recent call last):' and nothing else. Capture everything, then decide.
  $prevEA = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  $global:LASTEXITCODE = 0
  $rc = -1
  try {
    $out = & $script:PyExe $probe --release-dir $releaseDir --current $currentPath 2>&1
    $rc = $LASTEXITCODE
  } catch {
    Write-Host "probe[$label]: probe crashed: $($_.Exception.Message)"
    $out = @()
  } finally {
    $ErrorActionPreference = $prevEA
  }
  foreach ($line in @($out)) { Write-Host "probe[$label]: $line" }
  if ($rc -ne 0) { Write-Host "probe[$label]: exit code $rc" }
  return ($rc -eq 0)
}

# NOTE: the -c payload must contain NO double-quote characters -- PowerShell
# 5.1 does not escape embedded quotes when passing arguments to native
# commands, so a '"' inside would split the argument and corrupt the code.
$script:LegacyProbePy = @'
import hashlib, os, sys
sys.dont_write_bytecode = True
rel_dir = os.path.abspath(sys.argv[1])
want_ver, want_hash = sys.argv[2], sys.argv[3].lower()
sys.path.insert(0, rel_dir)
import bhkit
ver = getattr(bhkit, '__version__', None)
if ver != want_ver:
    print('LEGACY PROBE FAIL: __version__ %r != %r' % (ver, want_ver))
    sys.exit(1)
bf = os.path.normcase(os.path.abspath(bhkit.__file__))
root = os.path.normcase(rel_dir) + os.sep
if not bf.startswith(root):
    print('LEGACY PROBE FAIL: __file__ %r not under %r' % (bf, rel_dir))
    sys.exit(1)
entries = []
pkg = os.path.join(rel_dir, 'bhkit')
for r_, ds, fs in os.walk(pkg):
    ds[:] = [d for d in ds if d != '__pycache__']
    for fn in fs:
        p = os.path.join(r_, fn)
        rel = os.path.relpath(p, pkg).replace(os.sep, '/')
        if rel == 'manifest.json' or fn.lower().endswith('.pyc'):
            continue
        h = hashlib.sha256()
        with open(p, 'rb') as fh:
            for ch in iter(lambda: fh.read(65536), b''):
                h.update(ch)
        entries.append((rel, h.hexdigest()))
entries.sort(key=lambda e: e[0])
blob = '\n'.join('%s %s' % e for e in entries)
th = hashlib.sha256(blob.encode('utf-8')).hexdigest()
if th != want_hash:
    print('LEGACY PROBE FAIL: tree hash %s != %s' % (th, want_hash))
    sys.exit(1)
print('LEGACY PROBE PASS bhkit %s @ %s' % (ver, rel_dir))
'@

function Invoke-LegacyProbe([string]$releaseDir, [string]$expectVersion, [string]$expectHash, [string]$label) {
  # Installer-owned probe for releases that predate probe.py: a fresh python
  # -c sets PYTHONPATH to the release dir and asserts bhkit.__version__,
  # bhkit.__file__ under the release, and the canonical tree hash. The
  # release's own probe.py is NEVER executed for a legacy archive.
  try {
    $out = & $script:PyExe -B -c $script:LegacyProbePy $releaseDir $expectVersion $expectHash 2>&1
  } catch {
    # a crashed probe is a FAILED probe (see Invoke-Probe)
    Write-Host "probe[$label]: legacy probe crashed: $($_.Exception.Message)"
    return $false
  }
  foreach ($line in $out) { Write-Host "probe[$label]: $line" }
  return ($LASTEXITCODE -eq 0)
}

function Invoke-ReleaseProbe([string]$releaseDir, [string]$currentPath, [string]$expectVersion, [string]$expectHash, [string]$origin, [string]$label) {
  # Probe selection is by release ORIGIN, never by file presence: 'legacy'
  # uses the installer-owned probe (the release's own probe.py is NEVER
  # executed for a legacy archive, even when it happens to ship one);
  # 'build' uses the release's own probe.py.
  if ($origin -eq 'legacy') {
    return Invoke-LegacyProbe $releaseDir $expectVersion $expectHash $label
  }
  return Invoke-Probe $releaseDir $currentPath $label
}

# T-256 payloads -- same rule as $script:LegacyProbePy: NO double-quote
# characters anywhere (PS 5.1 does not escape them for native args).

$script:ModuleProbePy = @'
import importlib.util, importlib, os, sys
sys.dont_write_bytecode = True
rel = os.path.abspath(sys.argv[1])
sys.path.insert(0, rel)
mods = [m for m in sys.argv[2].split(',') if m]
# 'execute' = also import each module. Used for releases that carry a
# manifest (built by this installer): resolution alone would pass a module
# that raises on import, e.g. a broken intra-package dependency.
execute = len(sys.argv) > 3 and sys.argv[3] == 'execute'
missing = []
for m in mods:
    try:
        spec = importlib.util.find_spec('bhkit.' + m)
    except Exception:
        spec = None
    if spec is None:
        missing.append(m)
        continue
    if execute:
        try:
            importlib.import_module('bhkit.' + m)
        except Exception:
            missing.append(m)
if missing:
    print('MISSING ' + ','.join(missing))
    sys.exit(1)
print('RESOLVED ' + str(len(mods)))
'@

$script:LeaseSchemaPy = @'
import ast, sys
p = sys.argv[1]
tree = ast.parse(open(p, 'rb').read(), filename=p)
val = None
for node in tree.body:
    if isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id == 'SCHEMA_VERSION':
                try:
                    val = ast.literal_eval(node.value)
                except Exception:
                    val = None
if val is None:
    sys.exit(3)
print(int(val))
'@

$script:LeaseDbVersionPy = @'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute('PRAGMA query_only=ON')
try:
    print(int(con.execute('PRAGMA user_version').fetchone()[0]))
finally:
    con.close()
'@

$script:OfflineSelftestPy = @'
import importlib, os, sys
sys.dont_write_bytecode = True
rel = os.path.abspath(sys.argv[1])
sys.path.insert(0, rel)
try:
    m = importlib.import_module('bhkit.lease')
except Exception:
    print('NOLEASE')
    sys.exit(0)
hook = getattr(m, 'selftest_cases', None)
if not callable(hook):
    print('NOCASES')
    sys.exit(0)
cases = hook() or {}
fails = []
ran = 0
for name in sorted(cases):
    try:
        cases[name]()
        ran += 1
    except Exception as e:
        fails.append(name + ':' + type(e).__name__)
if fails:
    print('SELFTEST FAIL ' + ','.join(fails[:6]))
    sys.exit(1)
print('SELFTEST PASS ' + str(ran) + ' cases')
'@

function Get-RequiredModules([string]$releaseDir) {
  # T-256 required module surface: every top-level bhkit/*.py module the
  # release's manifest.json declares, UNION the $RequiredModules floor --
  # a release missing a floor module is degraded even when its own manifest
  # does not list it (e.g. a build sealed before the module existed).
  # Releases without manifest.json (legacy archives) get the floor alone.
  $mods = @{}
  foreach ($m in $script:RequiredModules) { $mods[$m] = $true }
  $mpath = Join-Path $releaseDir 'manifest.json'
  if (Test-Path -LiteralPath $mpath -PathType Leaf) {
    try {
      $man = Get-Content -LiteralPath $mpath -Raw -Encoding UTF8 | ConvertFrom-Json
      foreach ($f in @($man.files)) {
        $p = ([string]$f.path) -replace '\\', '/'
        if ($p -match '^bhkit/([^/]+)\.py$' -and $Matches[1] -ne '__init__') {
          $mods[$Matches[1]] = $true
        }
      }
    } catch {
      Write-Warning "module surface: manifest.json unreadable at '$mpath' ($($_.Exception.Message)) -- floor only"
    }
  }
  return @($mods.Keys | Sort-Object)
}

function Get-ModuleProbeResult([string]$releaseDir, [string[]]$mods) {
  # T-256 module-surface probe: a child python -c resolves each required
  # 'bhkit.<mod>' via importlib.util.find_spec against the RELEASE dir
  # (sys.path insert; bytecode writes off -- a sealed release must stay
  # byte-identical). Resolution = the module surface exists; it deliberately
  # does NOT execute module code (a legacy module may legitimately fail to
  # import standalone, e.g. action_guard needs lease.py which legacy lacks).
  # Returns @{ ok; missing }.
  $res = [pscustomobject]@{ ok = $false; missing = @() }
  if ($null -eq $mods -or $mods.Count -eq 0) { $res.ok = $true; return $res }
  $prevEA = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  $global:LASTEXITCODE = 0
  try {
    $execArg = if (Test-Path -LiteralPath (Join-Path $releaseDir 'manifest.json') -PathType Leaf) { 'execute' } else { 'resolve' }
    $out = & $script:PyExe -B -c $script:ModuleProbePy $releaseDir ($mods -join ',') $execArg 2>&1
    $code = $LASTEXITCODE
  } catch {
    $out = $null
    $code = -1
  } finally {
    $ErrorActionPreference = $prevEA
  }
  if ($code -eq 0) { $res.ok = $true; return $res }
  foreach ($line in @($out)) {
    $s = "$line"
    if ($s.StartsWith('MISSING ')) {
      $res.missing = @($s.Substring(8).Split(',') | Where-Object { $_ })
    }
  }
  if ($res.missing.Count -eq 0) { $res.missing = @($mods) }  # probe crashed -> fail closed
  return $res
}

function Invoke-ModuleProbe([string]$releaseDir, [string]$label) {
  # Prints the module-surface verdict line and returns the result object.
  $mods = Get-RequiredModules $releaseDir
  $res = Get-ModuleProbeResult $releaseDir $mods
  $em = [string][char]0x2014
  if ($res.ok) {
    Write-Host "probe[$label]: PASS ($($mods.Count) modules)"
  } else {
    Write-Host "probe[$label]: DEGRADED $em missing: $($res.missing -join ', ')"
  }
  return $res
}

function Get-TargetSchemaVersion([string]$releaseDir) {
  # T-256 schema guard input: SCHEMA_VERSION of <release>/bhkit/lease.py,
  # read via AST -- target code is NEVER executed for this check. $null when
  # the release ships no lease.py (the guard does not apply -- the
  # module-surface guard is what fires then) or the constant is not a
  # statically readable int.
  $lease = Join-Path $releaseDir 'bhkit\lease.py'
  if (-not (Test-Path -LiteralPath $lease -PathType Leaf)) { return $null }
  $prevEA = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  $global:LASTEXITCODE = 0
  try {
    $out = & $script:PyExe -B -c $script:LeaseSchemaPy $lease 2>$null
    $code = $LASTEXITCODE
  } catch {
    $out = $null
    $code = -1
  } finally {
    $ErrorActionPreference = $prevEA
  }
  if ($code -eq 0 -and $out) { return [int]$out }
  Write-Warning "schema guard: could not read SCHEMA_VERSION from '$lease' -- skipping comparison"
  return $null
}

function Get-LiveSchemaVersion {
  # T-256 schema guard input: PRAGMA user_version of the live lease DB,
  # read-only (query_only pragma -- the DB is never written). Path resolves
  # exactly like the kit: BH_LEASE_DB > HERMES_HOME > <lib>\..\state.
  # $null when no DB file exists (user_version is effectively 0).
  $db = Get-LeaseDbPath
  if (-not (Test-Path -LiteralPath $db -PathType Leaf)) { return $null }
  $prevEA = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  $global:LASTEXITCODE = 0
  try {
    $out = & $script:PyExe -B -c $script:LeaseDbVersionPy $db 2>$null
    $code = $LASTEXITCODE
  } catch {
    $out = $null
    $code = -1
  } finally {
    $ErrorActionPreference = $prevEA
  }
  if ($code -eq 0 -and $out) { return [int]$out }
  Write-Warning "schema guard: could not read user_version from '$db' -- skipping comparison"
  return $null
}

function Get-InstallRootHash([string[]]$roots) {
  # T-256 rehearsal proof: ONE sha256 over EVERY file under the given live
  # roots (TargetDir / ReleasesDir / pins file). Unlike Get-TreeHash there
  # are NO exclusions -- byte-identical means .pyc, manifest.json and
  # current.json count too. Missing roots are skipped; each entry is keyed
  # '<root-index>/<leaf>/<relpath>' so same-named leaves cannot collide.
  $lines = @()
  $idx = 0
  foreach ($root in $roots) {
    if (-not (Test-Path -LiteralPath $root)) { continue }
    $idx++
    $item = Get-Item -LiteralPath $root -Force
    $leaf = Split-Path $root -Leaf
    if ($item.PSIsContainer) {
      $rroot = $root.TrimEnd('\', '/')
      foreach ($f in @(Get-ChildItem -LiteralPath $root -Recurse -File -Force)) {
        $rel = $f.FullName.Substring($rroot.Length).TrimStart('\', '/') -replace '\\', '/'
        $h = Get-Sha256Hex $f.FullName
        $lines += "$idx/$leaf/$rel $h"
      }
    } else {
      $h = Get-Sha256Hex $root
      $lines += "$idx/$leaf $h"
    }
  }
  [Array]::Sort($lines, [System.StringComparer]::Ordinal)
  $sha = [System.Security.Cryptography.SHA256]::Create()
  $bytes = [System.Text.Encoding]::UTF8.GetBytes(($lines -join "`n"))
  -join ($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString('x2') })
}

function Invoke-OfflineSelftest([string]$releaseDir) {
  # T-256 rehearsal verification: run the release's OFFLINE selftest cases.
  # Only bhkit.lease.selftest_cases() is browser-free by contract (l1..l6 on
  # a temp BH_LEASE_DB); releases without lease.py report NOLEASE/NOCASES
  # and are not failures -- the module probe already covered the surface.
  $prevEA = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  $global:LASTEXITCODE = 0
  try {
    $out = & $script:PyExe -B -c $script:OfflineSelftestPy $releaseDir 2>&1
    $code = $LASTEXITCODE
  } catch {
    $out = $null
    $code = -1
  } finally {
    $ErrorActionPreference = $prevEA
  }
  foreach ($line in @($out)) { Write-Host "selftest[rehearsal]: $line" }
  return ($code -eq 0)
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
        Remove-Staging "$CurrentFile.bak"
      } else {
        [System.IO.File]::Move($back, $CurrentFile)
      }
    } elseif (Test-Path -LiteralPath $CurrentFile -PathType Leaf) {
      Remove-Staging $CurrentFile
    }
  } catch { Write-Host "rollback WARNING: could not restore current.json: $_" }
  if (-not $initWasShim -and $null -ne $prevInit) {
    try {
      [System.IO.File]::WriteAllText((Join-Path $TargetDir '__init__.py'),
        $prevInit, (New-Object System.Text.UTF8Encoding($false)))
    } catch { Write-Host "rollback WARNING: could not restore __init__.py: $_" }
  }
}

function Clear-MigrateArtifacts([string]$flatDir, [string]$shimDir) {
  # MigrateLegacy post-flip failure cleanup: delete every pointer artifact
  # this run created, BEFORE the flat dir is moved back. A stray current.json
  # inside the restored flat install would make the next MigrateLegacy refuse
  # it as "already a shim install", and the abandoned *.failed-shim-* dir
  # must not carry a live pointer. Deletions go through Remove-Staging.
  foreach ($p in @("$CurrentFile", "$CurrentFile.staged", "$CurrentFile.bak")) {
    if (Test-Path -LiteralPath $p -PathType Leaf) { Remove-Staging $p }
  }
  foreach ($d in @($flatDir, $shimDir)) {
    if (-not $d -or -not (Test-Path -LiteralPath $d -PathType Container)) { continue }
    Get-ChildItem -LiteralPath $d -File -Filter 'current.json*' -ErrorAction SilentlyContinue |
      ForEach-Object { Remove-Staging $_.FullName }
  }
}

function Read-Pins {
  if (-not (Test-Path -LiteralPath $PinsFile -PathType Leaf)) { return @() }
  try {
    $j = Get-Content -LiteralPath $PinsFile -Raw -Encoding UTF8 | ConvertFrom-Json
  } catch {
    throw "pins file unreadable: $PinsFile ($($_.Exception.Message))"
  }
  if ($null -eq $j -or $null -eq $j.pins) { return @() }
  return @($j.pins)
}

function Add-ReleasePin([string]$rid, [string]$ver, [string]$hash, [string]$commit, [string]$origin) {
  # Append/replace a pin entry; the file write is atomic (tmp + File.Replace).
  $pins = @(Read-Pins | Where-Object { $_.release_id -ne $rid })
  $pins += [ordered]@{
    release_id    = $rid
    version       = $ver
    tree_hash     = $hash
    source_commit = $commit
    origin        = $origin
    created_at    = (Get-Date -Format 'o')
  }
  $entries = foreach ($p in $pins) { $p | ConvertTo-Json -Depth 4 -Compress }
  $json = '{"schema":1,"pins":[' + ($entries -join ',') + ']}'
  $tmp = "$PinsFile.tmp$PID"
  [System.IO.File]::WriteAllText($tmp, $json, (New-Object System.Text.UTF8Encoding($false)))
  if (Test-Path -LiteralPath $PinsFile -PathType Leaf) {
    [System.IO.File]::Replace($tmp, $PinsFile, "$PinsFile.bak")
    Remove-Staging "$PinsFile.bak"
  } else {
    [System.IO.File]::Move($tmp, $PinsFile)
  }
}

function Get-LeaseDbPath {
  if ($env:BH_LEASE_DB) { return $env:BH_LEASE_DB }
  if ($env:HERMES_HOME) { return (Join-Path $env:HERMES_HOME 'state\bhkit-lease.sqlite') }
  $home = Split-Path $LibDir -Parent   # <hermes>\lib -> <hermes>
  return (Join-Path $home 'state\bhkit-lease.sqlite')
}

function Read-VerdictLine($out) {
  # First stdout line that parses as a T-245 verdict JSON object, else $null.
  # A lease.py predating --verdict-token never emits one -> caller fails closed.
  foreach ($line in @($out)) {
    try { $j = "$line" | ConvertFrom-Json -ErrorAction Stop } catch { continue }
    if ($null -ne $j -and $j.verdict) { return $j }
  }
  return $null
}

function Test-CollectableVerdict($verdict, [int]$code, [string]$fullDir) {
  # T-245 positive signal: exit 10 AND verdict 'collectable' AND the verdict's
  # release_dir resolves to the dir under review (full-path compare). Anything
  # less -- other exit codes, unparseable output, a verdict for another dir --
  # is a keep, never a delete.
  if ($code -ne 10 -or $null -eq $verdict) { return $false }
  if ($verdict.verdict -ne 'collectable' -or -not $verdict.release_dir) {
    return $false
  }
  try {
    return ([System.IO.Path]::GetFullPath([string]$verdict.release_dir) -eq $fullDir)
  } catch { return $false }
}

function Invoke-ReleaseGC([string]$activeDir, [string]$prevDir) {
  # Keep >= $KeepReleases release dirs (floor 2, D-019); a dir is removed only
  # when it is NOT active, NOT the previous (rollback target), NOT pinned,
  # and the release's own lease.py returns the POSITIVE collectable verdict
  # (T-245: exit 10 + matching release_dir). Every other outcome keeps the
  # dir -- an old lease.py, a crashed interpreter, a stale $LASTEXITCODE, an
  # unreadable registry can never be mistaken for "delete". T-245b: "removed"
  # means QUARANTINED -- renamed into <releases>\.gc\ on the same volume,
  # purged for real only after 7 days (Invoke-QuarantinePurge, run first;
  # a purge failure warns and never blocks GC).
  $purged = 0
  try { $purged = [int](Invoke-QuarantinePurge) }
  catch { Write-Host "WARNING: quarantine purge failed: $($_.Exception.Message)" }
  $quarantined = 0
  $keep = [Math]::Max(2, $KeepReleases)
  $pinned = @{}
  foreach ($p in (Read-Pins)) { $pinned[[string]$p.release_id] = $true }
  $dirs = @(Get-ChildItem -LiteralPath $ReleasesDir -Directory |
    Where-Object { $_.Name -notlike '.staging-*' -and $_.Name -ne '.gc' } |
    Sort-Object CreationTime)
  while ($dirs.Count -gt $keep) {
    $removed = $false
    foreach ($d in $dirs) {
      if ($dirs.Count -le $keep) { break }
      $full = [System.IO.Path]::GetFullPath($d.FullName)
      if ($activeDir -and $full -eq $activeDir) { continue }
      if ($prevDir -and $full -eq $prevDir) { continue }
      if ($pinned.ContainsKey($d.Name)) {
        Write-Host "keep release $($d.Name) -- pinned"
        continue
      }
      $leaseCli = Join-Path $d.FullName 'bhkit\lease.py'
      if (-not (Test-Path -LiteralPath $leaseCli -PathType Leaf)) {
        Write-Host "keep release $($d.Name) -- no lease.py (GC fails closed)"
        continue
      }
      # $global:LASTEXITCODE -- a plain `$LASTEXITCODE = 0` inside a function
      # creates a scope-local copy that SHADOWS the automatic variable (the
      # native runner only updates the global), pinning every read to 0.
      # $ErrorActionPreference='Continue' -- under 'Stop' PS 5.1 turns ANY
      # native stderr write (e.g. an old lease.py's argparse usage) into a
      # terminating NativeCommandError, which would fake "could not run" and
      # hide the real exit code; discovery failures still reach the catch.
      $global:LASTEXITCODE = 0
      $prevEA = $ErrorActionPreference
      $ErrorActionPreference = 'Continue'
      try {
        $out = & $script:PyExe $leaseCli --verdict-token release-in-use $d.FullName 2>$null
        $code = $LASTEXITCODE
      } catch {
        $out = $null
        $code = -1
      } finally {
        $ErrorActionPreference = $prevEA
      }
      $vj = Read-VerdictLine $out
      if (Test-CollectableVerdict $vj $code $full) {
        # The verdict compares release_dir as an exact string, but the same
        # directory can be spelled differently in the registry (8.3 vs long
        # form, different case): a live row under an alias spelling is
        # invisible to it and the dir would be quarantined while still in
        # use. Before deleting, re-ask the verdict for every registry
        # spelling that canonically names this dir; quarantine only when
        # ALL of them prove it idle. An unreadable snapshot or any
        # non-collectable alias verdict keeps the dir (fail closed).
        $aliasKeep = $false
        $global:LASTEXITCODE = 0
        $prevEA = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
          $snapOut = & $script:PyExe $leaseCli registry-snapshot 2>$null
          $snapCode = $LASTEXITCODE
        } catch { $snapOut = $null; $snapCode = -1 }
        finally { $ErrorActionPreference = $prevEA }
        $snap = $null
        if ($snapCode -eq 0 -and $null -ne $snapOut) {
          try { $snap = ($snapOut | Out-String) | ConvertFrom-Json -ErrorAction Stop } catch { $snap = $null }
        }
        $canonFull = $null
        if ($null -ne $snap -and $null -ne $snap.PSObject.Properties['registry']) {
          try { $canonFull = (Get-Item -LiteralPath $full -ErrorAction Stop).FullName } catch { $canonFull = $null }
        }
        if ($null -eq $snap -or $null -eq $canonFull) {
          $aliasKeep = $true
        } else {
          $seen = @{}
          foreach ($row in @($snap.registry)) {
            $rel = [string]$row.release_dir
            if (-not $rel -or $seen.ContainsKey($rel)) { continue }
            $canonRel = $null
            try { $canonRel = (Get-Item -LiteralPath $rel -ErrorAction Stop).FullName } catch { continue }
            if (-not [string]::Equals($canonRel, $canonFull, [System.StringComparison]::OrdinalIgnoreCase)) { continue }
            $seen[$rel] = $true
            # re-ask under the STORED spelling so lease.py's exact-string
            # compare actually sees this row (and its lease horizons)
            $global:LASTEXITCODE = 0
            $prevEA = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            try {
              $aout = & $script:PyExe $leaseCli --verdict-token release-in-use $rel 2>$null
              $acode = $LASTEXITCODE
            } catch { $aout = $null; $acode = -1 }
            finally { $ErrorActionPreference = $prevEA }
            $avj = Read-VerdictLine $aout
            $aFull = $null
            try { $aFull = [System.IO.Path]::GetFullPath($rel) } catch { $aFull = $null }
            if (-not (Test-CollectableVerdict $avj $acode $aFull)) {
              $aliasKeep = $true
              break
            }
          }
        }
        if ($aliasKeep) {
          Write-Host "keep release $($d.Name) -- registry names this dir under another path spelling and the re-check did not prove it idle (GC fails closed)"
          continue
        }
        $q = Quarantine-Release $d.FullName
        if ($q.moved) {
          $quarantined++
          Write-Host "gc'd release $($d.Name) -> $($q.dest) (positive collectable verdict, $($dirs.Count) -> $($dirs.Count - 1) releases)"
          $dirs = @($dirs | Where-Object { $_.FullName -ne $d.FullName })
          $removed = $true
          break
        }
        Write-Host "keep release $($d.Name) -- quarantine refused ($($q.reason))"
        continue
      }
      if ($code -eq 10) {
        Write-Host "keep release $($d.Name) -- collectable verdict names a different dir (GC fails closed)"
      } elseif ($code -eq -1) {
        Write-Host "keep release $($d.Name) -- could not run $script:PyExe (GC fails closed)"
      } elseif ($vj -and $vj.verdict -eq 'keep') {
        Write-Host "keep release $($d.Name) -- $($vj.reason)"
      } elseif ($code -ne 0) {
        Write-Host "keep release $($d.Name) -- old lease.py, no verdict token (GC disabled for this release)"
      } else {
        Write-Host "keep release $($d.Name) -- no collectable verdict (GC fails closed)"
      }
    }
    if (-not $removed) { break }  # nothing GC-safe left; floor/liveness respected
  }
  Write-Host "quarantined=$quarantined purged=$purged kept=$($dirs.Count)"
}

# --- resolve layout -------------------------------------------------------------
$LibDir = Split-Path $TargetDir -Parent
if ([string]::IsNullOrWhiteSpace($ReleasesDir)) {
  $ReleasesDir = Join-Path $LibDir 'bhkit-releases'
}
if ([string]::IsNullOrWhiteSpace($CurrentFile)) {
  $CurrentFile = Join-Path $TargetDir 'current.json'
}
$PinsFile = Join-Path $LibDir 'bhkit-pins.json'

if ($FlipTo) {
  if ($ReleaseId -and $ReleaseId -ne $FlipTo) {
    throw "-FlipTo '$FlipTo' conflicts with -ReleaseId '$ReleaseId'."
  }
  # -FlipTo supplies the release id for a rollback-family mode; it must
  # never silently turn a dry RehearseRollback into a REAL rollback.
  if ($Mode -ne 'RehearseRollback') { $Mode = 'Rollback' }
  $ReleaseId = $FlipTo
}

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
# Probe children print non-ASCII diagnostics; cp1252 stdout (CI) crashes them.
$env:PYTHONIOENCODING = 'utf-8'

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

function Write-CurrentStaged([string]$staged, [string]$ver, [string]$rid, [string]$releaseDir, [string]$hash) {
  $relPointer = Get-RelativePath (Split-Path $CurrentFile -Parent) $releaseDir
  $curObj = [ordered]@{
    schema      = 1
    version     = $ver
    release_id  = $rid
    release_dir = $relPointer
    tree_hash   = $hash
    flipped_at  = (Get-Date -Format 'o')
    flipped_by  = 'install-bhkit.ps1'
  }
  [System.IO.File]::WriteAllText($staged, ($curObj | ConvertTo-Json -Depth 4),
    (New-Object System.Text.UTF8Encoding($false)))
  return $relPointer
}

function Copy-PackageFiles([string]$srcPkg, [string]$dstPkg, [System.IO.FileInfo[]]$files = $null) {
  # Copy package files applying the canonical exclusions; returns file count.
  # $files is the caller-enumerated source set (Get-SourceFiles: git-tracked
  # only inside a work tree, everything + a warning outside one); when not
  # given it is enumerated here.
  $srcPkg = Get-CanonicalPath $srcPkg
  $dstPkg = Get-CanonicalPath $dstPkg
  $srcRoot = $srcPkg
  if ($null -eq $files) { $files = @(Get-SourceFiles $srcPkg) }
  $files = @($files | Where-Object {
    $rel = $_.FullName.Substring($srcRoot.Length).TrimStart('\','/') -replace '\\','/'
    (($rel -split '/') -notcontains '__pycache__') -and
      -not $_.Name.ToLowerInvariant().EndsWith('.pyc') -and
      -not (Test-IsRootArtifact $srcRoot $_) })
  foreach ($f in $files) {
    $rel = $f.FullName.Substring($srcPkg.TrimEnd('\','/').Length).TrimStart('\', '/')
    $dest = Join-Path $dstPkg $rel
    $destDir = Split-Path $dest
    if (-not (Test-Path -LiteralPath $destDir)) {
      $null = New-Item -ItemType Directory -Path $destDir -Force
    }
    Copy-Item -LiteralPath $f.FullName -Destination $dest -Force
  }
  return $files.Count
}

# ==============================================================================
if ($Mode -eq 'Build') {
  if ([string]::IsNullOrWhiteSpace($SourceDir)) {
    $SourceDir = Join-Path $RepoRoot 'kit'
  }
  $SourceBhkit = Join-Path $SourceDir 'bhkit'
  if (-not (Test-Path -LiteralPath (Join-Path $SourceBhkit '__init__.py') -PathType Leaf)) {
    throw "SourceDir '$SourceDir' does not contain 'bhkit\__init__.py'."
  }

  # provenance: the built tree must match a committed tree unless -AllowDirty
  $commit = ''
  $git = Get-Command git -ErrorAction SilentlyContinue
  if ($git) {
    $head = & git -C $RepoRoot rev-parse HEAD 2>$null
    if ($LASTEXITCODE -eq 0 -and $head) { $commit = "$head".Trim() }
  }
  if (-not $AllowDirty) {
    if (-not $commit) {
      throw "cannot verify a clean worktree (git missing or not a repo) -- use -AllowDirty."
    }
    $porc = & git -C $RepoRoot status --porcelain 2>$null
    if ($LASTEXITCODE -ne 0 -or @($porc).Count -gt 0) {
      throw "worktree is dirty -- commit first or pass -AllowDirty."
    }
  }

  if (-not $Version) { $Version = Read-BhkitVersion $SourceBhkit }
  $InitPath = Join-Path $TargetDir '__init__.py'

  # a flat install is NEVER overwritten: MigrateLegacy is the entry point
  if (Test-Path -LiteralPath $InitPath -PathType Leaf) {
    $ic = Get-Content -LiteralPath $InitPath -Raw -Encoding UTF8
    if ($ic -notmatch 'bhkit shim') {
      throw "target '$TargetDir' is a legacy flat install -- run -Mode MigrateLegacy first."
    }
  }

  # identity = tree hash of the package content (version is only a label);
  # hash exactly the file set Copy-PackageFiles will seal (git ls-files
  # inside a work tree, all files + warning outside one)
  $srcFiles = Get-SourceFiles $SourceBhkit -AllowUnverified:$AllowAllFiles
  $srcHash = Get-TreeHash $SourceBhkit $srcFiles
  $newId = "$Version+$($srcHash.Substring(0, 8))"
  $ReleaseDir = Join-Path $ReleasesDir $newId

  # content-identity check: same version already deployed?
  #   identical + ACTIVE      -> no-op (no writes)
  #   identical + not active  -> reactivate the existing release (no rebuild)
  #   different               -> throw; the existing release is never touched
  $skipDeploy = $false
  $needSeal = $true
  $probeOrigin = 'build'
  if (Test-Path -LiteralPath $ReleasesDir -PathType Container) {
    $match = $null
    $conflict = $null
    foreach ($d in (Get-ChildItem -LiteralPath $ReleasesDir -Directory |
        Where-Object { $_.Name.StartsWith("$Version+") })) {
      if (-not (Test-Path -LiteralPath (Join-Path $d.FullName 'bhkit') -PathType Container)) {
        throw "malformed release dir (no bhkit package): $($d.FullName)"
      }
      $eh = Get-TreeHash (Join-Path $d.FullName 'bhkit')
      if ($eh -eq $srcHash) { $match = $d.Name }
      else { $conflict = ,($d.Name, $eh); break }
    }
    if ($match) {
      if ((Get-ActiveReleaseId) -eq $match) {
        Write-Output "no-op: identical content"
        $skipDeploy = $true
      } else {
        $newId = $match
        $ReleaseDir = Join-Path $ReleasesDir $newId
        $needSeal = $false
        Write-Output "identical content already sealed as $newId -- reactivating (no rebuild)"
      }
    } elseif ($conflict) {
      throw "release for version '$Version' already exists with different content: '$($conflict[0])' hash $($conflict[1]) vs new $srcHash -- refusing to overwrite; bump __version__."
    }
  }

  if (-not $skipDeploy) {
    # snapshot previous state (probe-failure restore + GC 'previous' guard)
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
    $prevActiveDir = Get-ActiveReleaseDir

    foreach ($d in @($LibDir, $ReleasesDir, $TargetDir)) {
      if (-not (Test-Path -LiteralPath $d)) {
        $null = New-Item -ItemType Directory -Path $d -Force
      }
    }
    Get-ChildItem -LiteralPath $ReleasesDir -Directory -Filter '.staging-*' -ErrorAction SilentlyContinue |
      ForEach-Object { Remove-Staging $_.FullName }

    Write-Output "deploying bhkit $Version -> $ReleaseDir (lib: $LibDir, python: $PythonExe, commit: $(if ($commit) { $commit } else { 'unrecorded' }))"

    if ($needSeal) {
      # build -> seal -> move -> re-verify -> pin
      $ts = Get-Date -Format 'yyyyMMdd-HHmmssfff'
      $staging = Join-Path $ReleasesDir ".staging-$ts-$PID"
      $null = New-Item -ItemType Directory -Path (Join-Path $staging 'bhkit') -Force
      $count = Copy-PackageFiles $SourceBhkit (Join-Path $staging 'bhkit') $srcFiles
      $stageHash = Get-TreeHash (Join-Path $staging 'bhkit')
      if ($stageHash -ne $srcHash) {
        # Say WHICH file drifted: a bare hash pair cost a full CI round trip.
        $diag = Get-TreeHashDiff $SourceBhkit (Join-Path $staging 'bhkit')
        Remove-Staging $staging
        throw "staging hash drift ($stageHash != $srcHash) -- aborting before seal.$diag"
      }
      Write-ReleaseManifest $staging $Version $newId $srcHash
      [System.IO.Directory]::Move($staging, $ReleaseDir)
      Invoke-FaultPoint 'build.after-seal'
      $sealed = Get-TreeHash (Join-Path $ReleaseDir 'bhkit')
      if ($sealed -ne $srcHash) {
        throw "sealed release hash drift ($sealed != $srcHash) at $ReleaseDir."
      }
      Add-ReleasePin $newId $Version $srcHash $commit 'build'
      Write-Output "built release $newId ($count files + manifest) at $ReleaseDir"
    } else {
      # reactivation: the release dir already exists sealed -- make sure it
      # is pinned (an unpinned dir cannot be verified on a later rollback)
      # and probe by the pin's origin (a byte-identical legacy archive is
      # still probed the legacy way).
      $exPin = Read-Pins | Where-Object { $_.release_id -eq $newId } | Select-Object -First 1
      if ($exPin) {
        $probeOrigin = [string]$exPin.origin
      } else {
        $probeOrigin = if ($newId -like '*+legacy.*') { 'legacy' } else { 'build' }
        Add-ReleasePin $newId $Version $srcHash $commit $probeOrigin
      }
      if ($probeOrigin -ne 'legacy') { $probeOrigin = 'build' }
    }

    # stage pointer -> CANDIDATE probe -> shim -> atomic flip -> ACTIVE probe
    $staged = "$CurrentFile.staged"
    $relPointer = Write-CurrentStaged $staged $Version $newId $ReleaseDir $srcHash
    Write-Output "staged candidate pointer -> $relPointer"

    # a deployable BUILD release must be able to verify and drain itself:
    # probe.py (verify), lease.py (drain/registry), core.py (the kit). Missing
    # payload = failed candidate. Legacy archives are exempt -- the
    # installer-owned legacy probe verifies them instead.
    if ($probeOrigin -eq 'build') {
      foreach ($req in @('probe.py', 'lease.py', 'core.py')) {
        if (-not (Test-Path -LiteralPath (Join-Path $ReleaseDir "bhkit\$req") -PathType Leaf)) {
          Remove-Staging $staged
          throw "CANDIDATE PROBE FAILED for $newId -- release is missing '$req' (a deployable release must contain probe.py, lease.py and core.py); current.json NOT flipped."
        }
      }
    }

    if (-not (Invoke-ReleaseProbe $ReleaseDir $staged $Version $srcHash $probeOrigin 'candidate')) {
      Remove-Staging $staged
      throw "CANDIDATE PROBE FAILED for $newId -- current.json NOT flipped."
    }
    if (-not $initWasShim) {
      [System.IO.File]::WriteAllText($InitPath, $SHIM, (New-Object System.Text.UTF8Encoding($false)))
      Write-Output "wrote shim __init__.py"
    }
    Invoke-FaultPoint 'build.before-flip'
    # T-256: probe the SEALED release before touching the pointer. A release
    # built by this installer must satisfy its own manifest at import time,
    # not just at resolution time -- nothing is activated until it does.
    $preRes = Invoke-ModuleProbe $ReleaseDir 'build'
    if (@($preRes.missing).Count -gt 0) {
      Remove-Staging $staged
      throw "BUILD PROBE FAILED -- sealed release '$newId' is missing required module(s): $($preRes.missing -join ', ') -- nothing activated."
    }
    if (-not (Invoke-AtomicFlip $staged $CurrentFile)) {
      # The pointer was NOT flipped -- staged file left for diagnosis; state unchanged.
      if (-not $initWasShim -and $null -ne $prevInitContent) {
        [System.IO.File]::WriteAllText($InitPath, $prevInitContent, (New-Object System.Text.UTF8Encoding($false)))
      }
      throw "atomic flip FAILED (reader held current.json open) -- deploy aborted, previous pointer intact."
    }
    Write-Output "flipped current.json -> $newId"
    Invoke-FaultPoint 'build.after-flip'
    $activeOk = Invoke-ReleaseProbe $ReleaseDir $CurrentFile $Version $srcHash $probeOrigin 'active'
    # T-256: the module surface is part of "safe to activate" -- a release
    # whose required modules do not resolve is rolled back like any probe
    # failure (Build has no -AllowModuleLoss: a fresh seal missing modules
    # is a build bug, never an acceptable downgrade).
    $modRes = Invoke-ModuleProbe $ReleaseDir 'active'
    if (-not $activeOk -or $modRes.missing.Count -gt 0) {
      Restore-PreviousState $initWasShim $prevInitContent $prevCurrentContent $hadCurrent
      throw "POST-FLIP PROBE FAILED -- rolled current.json back to the previous release."
    }
    Write-Output "active release verified: $newId"

    Invoke-ReleaseGC ([System.IO.Path]::GetFullPath($ReleaseDir)) $prevActiveDir
    Remove-Staging $staged
    Write-Output "deployed $newId OK"
  }
}
# ==============================================================================
elseif ($Mode -eq 'MigrateLegacy') {
  $InitPath = Join-Path $TargetDir '__init__.py'
  if (-not (Test-Path -LiteralPath $InitPath -PathType Leaf)) {
    throw "MigrateLegacy: no flat install at '$TargetDir' (missing __init__.py)."
  }
  # A kill between the flip and the pre-shim rename leaves a valid pointer
  # inside the still-flat dir. It is an artifact of the interrupted migrate,
  # not a shim install: drop pointer/staging files before deciding.
  $strayPtr = @(Get-ChildItem -LiteralPath $TargetDir -File -Filter 'current.json*' -ErrorAction SilentlyContinue)
  if ($strayPtr -and ((Get-Content -LiteralPath $InitPath -Raw -Encoding UTF8) -notmatch 'bhkit shim')) {
    Write-Warning "removing stranded migrate pointer from flat dir (interrupted run)"
    foreach ($p in $strayPtr) { Remove-Staging $p.FullName }
  }
  if (Test-Path -LiteralPath $CurrentFile -PathType Leaf) {
    throw "MigrateLegacy: '$CurrentFile' exists -- target is already a shim install."
  }
  $initContent = Get-Content -LiteralPath $InitPath -Raw -Encoding UTF8
  if ($initContent -match 'bhkit shim') {
    throw "MigrateLegacy: '$TargetDir' is already a shim install -- nothing to migrate."
  }
  $oldVer = Read-BhkitVersion $TargetDir

  # H_live: hash of the LIVE flat package -- the release must reproduce it.
  # Hash the same set Copy-PackageFiles will archive; ALWAYS the disk set --
  # a flat install inside a git work tree must not lose untracked modules.
  $flatFiles = Get-SourceFiles $TargetDir -AllFiles
  $H = Get-TreeHash $TargetDir $flatFiles
  if ($ExpectedHash) {
    if ($ExpectedHash -notmatch '^[0-9a-fA-F]{64}$') {
      throw "-ExpectedHash must be 64 hex chars (got '$ExpectedHash')."
    }
    if ($ExpectedHash.ToLowerInvariant() -ne $H) {
      throw "MigrateLegacy: flat dir hash $H != -ExpectedHash $($ExpectedHash.ToLowerInvariant()) -- refusing to archive unverified bytes."
    }
  }

  $h8 = $H.Substring(0, 8)
  $rid = if ($LegacyId) { $LegacyId } else { "$oldVer+legacy.$h8" }
  $dest = Join-Path $ReleasesDir $rid

  foreach ($d in @($LibDir, $ReleasesDir)) {
    if (-not (Test-Path -LiteralPath $d)) {
      $null = New-Item -ItemType Directory -Path $d -Force
    }
  }
  Get-ChildItem -LiteralPath $ReleasesDir -Directory -Filter '.staging-*' -ErrorAction SilentlyContinue |
    ForEach-Object { Remove-Staging $_.FullName }

  $ts = Get-Date -Format 'yyyyMMdd-HHmmssfff'
  if (Test-Path -LiteralPath $dest -PathType Container) {
    $eh = Get-TreeHash (Join-Path $dest 'bhkit')
    if ($eh -ne $H) {
      throw "release dir '$dest' already exists with different content ($eh != $H) -- refusing."
    }
    Write-Output "reusing existing legacy release $rid"
  } else {
    # COPY only -- the source flat dir is never touched, never built from.
    $staging = Join-Path $ReleasesDir ".staging-$ts-$PID"
    $null = New-Item -ItemType Directory -Path (Join-Path $staging 'bhkit') -Force
    Copy-PackageFiles $TargetDir (Join-Path $staging 'bhkit') $flatFiles | Out-Null
    $H2 = Get-TreeHash (Join-Path $staging 'bhkit')
    if ($H2 -ne $H) {
      $diag = Get-TreeHashDiff $TargetDir (Join-Path $staging 'bhkit')
      $srcN = @(Get-ChildItem -LiteralPath $TargetDir -Recurse -File).Count
      $dstN = @(Get-ChildItem -LiteralPath (Join-Path $staging 'bhkit') -Recurse -File).Count
      Remove-Staging $staging
      throw "staging copy drifted ($H2 != $H, src files=$srcN dst files=$dstN) -- aborting before move.$diag"
    }
    Invoke-FaultPoint 'migrate.after-copy'
    [System.IO.Directory]::Move($staging, $dest)
    $H3 = Get-TreeHash (Join-Path $dest 'bhkit')
    if ($H3 -ne $H) {
      throw "moved release hash drift ($H3 != $H) at $dest."
    }
    Write-Output "archived flat install as legacy release $rid"
  }
  Add-ReleasePin $rid $oldVer $H '' 'legacy'

  # drain check: refuse to flip while a live pid holds the old dir open. The
  # lease registry is authoritative when present; without it -Force is required.
  # T-245: "drained" needs the POSITIVE collectable verdict (exit 10 + matching
  # release_dir) -- an old flat lease.py cannot emit one, so the repo copy
  # (always verdict-capable) answers for it; anything less refuses.
  $flatLease = Join-Path $TargetDir 'lease.py'
  $repoLease = Join-Path $RepoRoot 'kit\bhkit\lease.py'
  $db = Get-LeaseDbPath
  $drained = $false
  $drainWhy = 'no verdict-capable lease.py'
  if (Test-Path -LiteralPath $db -PathType Leaf) {
    $full = [System.IO.Path]::GetFullPath($TargetDir)
    foreach ($leaseCli in @($flatLease, $repoLease)) {
      if (-not $leaseCli -or -not (Test-Path -LiteralPath $leaseCli -PathType Leaf)) { continue }
      # $global:LASTEXITCODE + $ErrorActionPreference='Continue' -- see
      # Invoke-ReleaseGC for why both are required to read the real exit code.
      $global:LASTEXITCODE = 0
      $prevEA = $ErrorActionPreference
      $ErrorActionPreference = 'Continue'
      try {
        $out = & $script:PyExe $leaseCli --db $db --verdict-token release-in-use $TargetDir 2>$null
        $code = $LASTEXITCODE
      } catch {
        $out = $null
        $code = -1
      } finally {
        $ErrorActionPreference = $prevEA
      }
      $vj = Read-VerdictLine $out
      if ($null -eq $vj -and $code -ne 10) { continue }  # no verdict emitted -> try the next lease.py
      if (Test-CollectableVerdict $vj $code $full) {
        $drained = $true
      } elseif ($vj -and $vj.reason) {
        $drainWhy = [string]$vj.reason
      } else {
        $drainWhy = "no collectable verdict (exit $code)"
      }
      break   # a verdict-capable lease.py answered -- trust it, no fallback
    }
  }
  if ($drained) {
    Write-Output "drain check: no live pid holds the flat dir (lease registry, positive verdict)"
  } elseif (Test-Path -LiteralPath $db -PathType Leaf) {
    throw "MigrateLegacy: cannot prove '$TargetDir' is drained ($drainWhy) -- drain first, then re-run."
  } elseif (-not $Force) {
    throw "MigrateLegacy: no lease registry present to prove the flat install is drained -- re-run with -Force to proceed."
  } else {
    Write-Output "drain check: no lease registry present; -Force accepted"
  }

  # flip current.json atomically (in the still-intact flat dir)
  Invoke-FaultPoint 'migrate.before-flip'
  $staged = "$CurrentFile.staged"
  $relPointer = Write-CurrentStaged $staged $oldVer $rid $dest $H
  Write-Output "staged candidate pointer -> $relPointer"
  if (-not (Invoke-AtomicFlip $staged $CurrentFile)) {
    throw "atomic flip FAILED -- migrate aborted, flat install untouched."
  }
  Invoke-FaultPoint 'migrate.after-flip'

  # rename the old flat dir aside -- KEPT, never deleted
  $preShim = Join-Path $LibDir "bhkit.pre-shim-$ts"
  [System.IO.Directory]::Move($TargetDir, $preShim)
  Write-Output "kept flat install at $preShim"

  # fresh shim dir: shim __init__.py + the flipped pointer
  $null = New-Item -ItemType Directory -Path $TargetDir -Force
  [System.IO.File]::WriteAllText($InitPath, $SHIM, (New-Object System.Text.UTF8Encoding($false)))
  $null = Write-CurrentStaged $staged $oldVer $rid $dest $H
  $flip2ok = Invoke-AtomicFlip $staged $CurrentFile
  # TEST-ONLY hook (BHKIT_TEST_FAIL_MIGRATE): simulate post-flip failures so
  # the restore path can be exercised; never set outside tests.
  if ($env:BHKIT_TEST_FAIL_MIGRATE -eq 'after-flip') { $flip2ok = $false }
  if (-not $flip2ok) {
    Clear-MigrateArtifacts $preShim $TargetDir
    [System.IO.Directory]::Move($TargetDir, "$TargetDir.failed-shim-$ts")
    [System.IO.Directory]::Move($preShim, $TargetDir)
    throw "shim flip FAILED -- restored the flat install at '$TargetDir'."
  }

  # installer-owned legacy probe: never run the release's own probe.py
  $probeOk = Invoke-LegacyProbe $dest $oldVer $H 'active'
  if ($env:BHKIT_TEST_FAIL_MIGRATE -eq 'probe') { $probeOk = $false }
  if (-not $probeOk) {
    Clear-MigrateArtifacts $preShim $TargetDir
    [System.IO.Directory]::Move($TargetDir, "$TargetDir.failed-shim-$ts")
    [System.IO.Directory]::Move($preShim, $TargetDir)
    throw "LEGACY PROBE FAILED post-flip -- restored the flat install at '$TargetDir'."
  }
  Remove-Staging $staged
  Write-Output "migrated legacy $oldVer -> $rid; flat bytes kept at $preShim"
}
# ==============================================================================
elseif ($Mode -eq 'Rollback') {
  if (-not $ReleaseId) {
    throw "-Mode Rollback requires -ReleaseId <id> (or -FlipTo <id>)."
  }
  # -ReleaseId is opaque -- may contain '+'; never cast to [version].
  $pin = Read-Pins | Where-Object { $_.release_id -eq $ReleaseId } | Select-Object -First 1
  if (-not $pin) {
    throw "no pin for release '$ReleaseId' in $PinsFile -- refusing to roll back to unverified content."
  }
  $ReleaseDir = Join-Path $ReleasesDir $ReleaseId
  if (-not (Test-Path -LiteralPath (Join-Path $ReleaseDir 'bhkit') -PathType Container)) {
    throw "release dir for '$ReleaseId' missing: $ReleaseDir"
  }
  $disk = Get-TreeHash (Join-Path $ReleaseDir 'bhkit')
  if ($disk -ne $pin.tree_hash) {
    throw "release '$ReleaseId' tree hash $disk != pinned $($pin.tree_hash) -- refusing to roll back to tampered content."
  }
  $ver = [string]$pin.version
  $origin = [string]$pin.origin
  if ($origin -ne 'legacy') { $origin = 'build' }

  $InitPath = Join-Path $TargetDir '__init__.py'
  $hadInit = Test-Path -LiteralPath $InitPath -PathType Leaf
  $prevInitContent = $null
  $initWasShim = $false
  if ($hadInit) {
    $prevInitContent = Get-Content -LiteralPath $InitPath -Raw -Encoding UTF8
    $initWasShim = ($prevInitContent -match 'bhkit shim')
    if (-not $initWasShim) {
      throw "target '$TargetDir' is a flat install, not a shim deploy -- nothing to roll back (use -Mode MigrateLegacy)."
    }
  }

  # T-256 module-surface guard: a rollback that drops required modules is a
  # DEGRADED downgrade -- refuse BEFORE any pointer write (current.json
  # stays untouched) unless -AllowModuleLoss explicitly accepts it.
  $reqMods = Get-RequiredModules $ReleaseDir
  $preMods = Get-ModuleProbeResult $ReleaseDir $reqMods
  if ($preMods.missing.Count -gt 0) {
    $missingList = $preMods.missing -join ', '
    if ($AllowModuleLoss) {
      Write-Warning "module loss accepted for '$ReleaseId': missing required module(s): $missingList (-AllowModuleLoss)"
    } else {
      throw "module-surface check FAILED for '$ReleaseId': missing required module(s): $missingList -- refusing to roll back (pass -AllowModuleLoss to accept a degraded release)."
    }
  }

  # T-256 schema guard: a target whose lease.py declares an OLDER
  # SCHEMA_VERSION than the live lease DB's user_version would run against a
  # schema it does not understand -- refuse unless -AllowSchemaDowngrade.
  # A target with no lease.py skips this: the module-surface guard above is
  # what covers that case.
  $targetSchema = Get-TargetSchemaVersion $ReleaseDir
  if ($null -ne $targetSchema) {
    $liveSchema = Get-LiveSchemaVersion
    if ($null -ne $liveSchema -and $targetSchema -lt $liveSchema) {
      $schemaMsg = "schema guard: '$ReleaseId' ships lease SCHEMA_VERSION $targetSchema but the live lease DB is at user_version $liveSchema (newer) -- refusing rollback"
      if ($AllowSchemaDowngrade) {
        Write-Warning "$schemaMsg -- proceeding anyway (-AllowSchemaDowngrade)"
      } else {
        throw "$schemaMsg (pass -AllowSchemaDowngrade to accept a schema downgrade)."
      }
    }
  }

  $hadCurrent = Test-Path -LiteralPath $CurrentFile -PathType Leaf
  $prevCurrentContent = $null
  if ($hadCurrent) {
    $prevCurrentContent = Get-Content -LiteralPath $CurrentFile -Raw -Encoding UTF8
  }

  foreach ($d in @($LibDir, $TargetDir)) {
    if (-not (Test-Path -LiteralPath $d)) {
      $null = New-Item -ItemType Directory -Path $d -Force
    }
  }
  $staged = "$CurrentFile.staged"
  $relPointer = Write-CurrentStaged $staged $ver $ReleaseId $ReleaseDir $disk
  Write-Output "rollback to $ReleaseId -> $relPointer"

  if (-not $initWasShim) {
    [System.IO.File]::WriteAllText($InitPath, $SHIM, (New-Object System.Text.UTF8Encoding($false)))
    Write-Output "wrote shim __init__.py"
  }
  if (-not (Invoke-AtomicFlip $staged $CurrentFile)) {
    if (-not $initWasShim -and $null -ne $prevInitContent) {
      [System.IO.File]::WriteAllText($InitPath, $prevInitContent, (New-Object System.Text.UTF8Encoding($false)))
    }
    throw "atomic flip FAILED (reader held current.json open) -- rollback aborted, previous pointer intact."
  }
  $activeOk = Invoke-ReleaseProbe $ReleaseDir $CurrentFile $ver $disk $origin 'active'
  # T-256: report the module surface honestly. DEGRADED is only acceptable
  # when -AllowModuleLoss was given (the pre-flip guard already refused
  # otherwise); anything else restores the previous pointer like a probe fail.
  $modRes = Invoke-ModuleProbe $ReleaseDir 'active'
  $modMissing = @($modRes.missing)
  $degradedOk = ($modMissing.Count -gt 0 -and $AllowModuleLoss)
  if (-not $activeOk -or ($modMissing.Count -gt 0 -and -not $degradedOk)) {
    Restore-PreviousState $initWasShim $prevInitContent $prevCurrentContent $hadCurrent
    throw "ROLLBACK PROBE FAILED -- previous pointer restored."
  }
  Remove-Staging $staged
  if ($modMissing.Count -gt 0) {
    Write-Output "rolled back to $ReleaseId OK -- DEGRADED (missing modules: $($modMissing -join ', '))"
  } else {
    Write-Output "rolled back to $ReleaseId OK"
  }
}
# ==============================================================================
elseif ($Mode -eq 'RehearseRollback') {
  if (-not $ReleaseId) {
    throw "-Mode RehearseRollback requires -ReleaseId <id> (or -FlipTo <id>)."
  }
  # T-256 dry rehearsal: run the REAL Rollback mode against a temp copy of
  # the install, then prove the live root is byte-identical. The child
  # process gets its own TargetDir/ReleasesDir/pins under $env:TEMP plus a
  # COPY of the lease DB (via BH_LEASE_DB) so even the schema guard and any
  # probe registry round-trips cannot touch live state. This mode writes
  # NOTHING to the live install: no current.json, no pins file, no release
  # dir -- verified by hashing every live file before and after.
  $liveRoots = @()
  foreach ($p in @($TargetDir, $ReleasesDir, $PinsFile)) {
    if (Test-Path -LiteralPath $p) { $liveRoots += $p }
  }
  $hashBefore = Get-InstallRootHash $liveRoots
  Write-Output "rehearsal live-root hash (before): $hashBefore"

  $tmpBase = $env:TEMP
  if (-not $tmpBase) { $tmpBase = $env:TMP }
  if (-not $tmpBase) { $tmpBase = [System.IO.Path]::GetTempPath() }
  $tmpRoot = Join-Path $tmpBase ("bhkit-rehearse-{0}-{1}" -f (Get-Date -Format 'yyyyMMdd-HHmmssfff'), $PID)
  $code = 1
  $prevLeaseDb = $env:BH_LEASE_DB
  try {
    $rehLib = Join-Path $tmpRoot 'lib'
    $rehTarget = Join-Path $rehLib (Split-Path $TargetDir -Leaf)
    $rehReleases = Join-Path $rehLib (Split-Path $ReleasesDir -Leaf)
    $null = New-Item -ItemType Directory -Path $rehLib -Force
    Copy-Item -LiteralPath $TargetDir -Destination $rehTarget -Recurse -Force
    if (Test-Path -LiteralPath $ReleasesDir -PathType Container) {
      Copy-Item -LiteralPath $ReleasesDir -Destination $rehReleases -Recurse -Force
    }
    if (Test-Path -LiteralPath $PinsFile -PathType Leaf) {
      Copy-Item -LiteralPath $PinsFile -Destination (Join-Path $rehLib 'bhkit-pins.json') -Force
    }
    # Lease DB copy: the child's schema guard and any build-origin probe
    # registry writes must see the same user_version WITHOUT touching the
    # live DB file. The redirect is unconditional: when no live DB exists yet,
    # the probe inside the child would otherwise create one in the real state
    # dir, which the install-root hash does not cover (review finding, PR #7).
    $liveDb = Get-LeaseDbPath
    $liveDbExisted = Test-Path -LiteralPath $liveDb -PathType Leaf
    $liveDbHashBefore = if ($liveDbExisted) { Get-Sha256Hex $liveDb } else { '' }
    $rehState = Join-Path $tmpRoot 'state'
    $null = New-Item -ItemType Directory -Path $rehState -Force
    $rehDb = Join-Path $rehState 'bhkit-lease.sqlite'
    if ($liveDbExisted) {
      Copy-Item -LiteralPath $liveDb -Destination $rehDb -Force
      foreach ($side in @('-wal', '-shm')) {
        $sp = "$liveDb$side"
        if (Test-Path -LiteralPath $sp -PathType Leaf) {
          Copy-Item -LiteralPath $sp -Destination "$rehDb$side" -Force
        }
      }
    }
    $env:BH_LEASE_DB = $rehDb
    $psExe = (Get-Process -Id $PID).Path
    $childArgs = @('-NoProfile', '-File', $PSCommandPath,
      '-Mode', 'Rollback', '-ReleaseId', $ReleaseId,
      '-TargetDir', $rehTarget, '-ReleasesDir', $rehReleases,
      '-PythonExe', $script:PyExe)
    if ($AllowModuleLoss) { $childArgs += '-AllowModuleLoss' }
    if ($AllowSchemaDowngrade) { $childArgs += '-AllowSchemaDowngrade' }
    Write-Output "rehearsal: running rollback on temp copy ($tmpRoot)"
    $prevEA = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
      & $psExe @childArgs
      $code = $LASTEXITCODE
    } finally {
      $ErrorActionPreference = $prevEA
    }
    if ($code -eq 0) {
      # Verify the rehearsed release: imports were probed inside the child
      # rollback; here run the offline selftest cases (lease l1..l6).
      $rehCur = Get-Content -LiteralPath (Join-Path $rehTarget 'current.json') -Raw -Encoding UTF8 | ConvertFrom-Json
      $rehRel = [string]$rehCur.release_dir
      if (-not [System.IO.Path]::IsPathRooted($rehRel)) {
        $rehRel = Join-Path $rehTarget $rehRel
      }
      $rehRel = [System.IO.Path]::GetFullPath($rehRel)
      if (-not (Invoke-OfflineSelftest $rehRel)) { $code = 1 }
    }
  } catch {
    Write-Output "rehearsal FAILED: $($_.Exception.Message)"
    $code = 1
  } finally {
    $env:BH_LEASE_DB = $prevLeaseDb
    Remove-Staging $tmpRoot
  }
  $hashAfter = Get-InstallRootHash $liveRoots
  Write-Output "rehearsal live-root hash (after):  $hashAfter"
  if ($hashAfter -ne $hashBefore) {
    Write-Output "rehearsal FAILED: live install changed during rehearsal"
    exit 1
  }
  # The lease DB lives outside the hashed roots, so check it explicitly.
  $liveDbNow = Test-Path -LiteralPath $liveDb -PathType Leaf
  if ($liveDbNow -ne $liveDbExisted) {
    Write-Output "rehearsal FAILED: live lease DB presence changed during rehearsal ($liveDb)"
    exit 1
  }
  if ($liveDbExisted) {
    $h1 = Get-Sha256Hex $liveDb
    if ($liveDbHashBefore -and $h1 -ne $liveDbHashBefore) {
      Write-Output "rehearsal FAILED: live lease DB modified during rehearsal ($liveDb)"
      exit 1
    }
  }
  exit $code
}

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
