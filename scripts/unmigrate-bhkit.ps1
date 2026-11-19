param(
  [string]$TargetDir = "$env:LOCALAPPDATA\hermes\lib\bhkit",
  [string]$ReleasesDir = "",
  [string]$CurrentFile = "",
  [string]$PythonExe = "",
  [switch]$DryRun
)
$ErrorActionPreference = 'Stop'

# unmigrate-bhkit.ps1 -- standalone rescue path (T-272, decision D-055
# Round 10 section 4.5). Converts a manifest-based bhkit install back to a
# FLAT legacy layout built from the CURRENTLY ACTIVE release slot. This is
# deliberately a SEPARATE script: NOT a new installer mode and it shares no
# code with scripts/install-bhkit.ps1 -- only the same canonical contracts
# (tree-hash algorithm, lease verdict token, env path resolution).
#
# Authoritative order of operations (each step fails closed):
#   lock -> drain -> snapshot -> build flat from active slot -> verify hash
#   -> swap -> smoke -> remove manifest/state -> rename versioned releases
#
#   lock      BEGIN IMMEDIATE write lock on the lease registry DB -- the
#             same lock lease.py takes. A second un-migrate cannot acquire
#             it and refuses; while held, no agent can register a new lease
#             mid-run, so the drain answer stays true through the swap.
#   drain     every touched dir must earn the POSITIVE collectable verdict
#             (lease.py --verdict-token release-in-use: exit 10 + matching
#             release_dir). Anything less refuses before any mutation --
#             liveness is NEVER re-implemented here.
#   snapshot  current.json + the active release_dir + the target's own
#             files are copied under <TargetDir>\unmigrate-staging-<ts>.
#   build     the flat tree is staged from <active>\bhkit -- the package
#             copy MigrateLegacy un-did.
#   verify    staged flat tree hash must equal tree_hash in current.json.
#   swap      staged files move into <TargetDir> (copy to temp + rename
#             per file, bounded retries); failure restores the snapshot.
#   smoke     python -c "import bhkit" with the lib root on sys.path and
#             bhkit.__file__ proven under <TargetDir>; failure restores the
#             snapshot and exits non-zero with the failure printed.
#   cleanup   current.json* pointer artifacts deleted; bhkit-pins.json and
#             bhkit-releases are RENAMED to *-unmigrated-<ts> -- kept,
#             never deleted (retention is a later manual step).
#
# -DryRun prints the exact planned actions and exits 0 without writing.
# TEST-ONLY: BHKIT_TEST_FAIL_UNMIGRATE=smoke forces the post-swap import to
# fail so the snapshot-restore path can be exercised. Never set outside tests.

$RepoRoot = Split-Path $PSScriptRoot

# --- canonical helpers (same contracts as the installer's; no shared code) ---

function Get-CanonicalPath([string]$path) {
  # Canonical (long-form) absolute path -- see install-bhkit.ps1 for why an
  # 8.3 caller-supplied path corrupts every substring compare.
  $item = Get-Item -LiteralPath $path -ErrorAction Stop
  return $item.FullName.TrimEnd('\', '/')
}

function Test-IsRootArtifact([string]$rootFullName, [System.IO.FileInfo]$file) {
  $rel = $file.FullName.Substring($rootFullName.TrimEnd('\','/').Length).TrimStart('\','/') -replace '\\','/'
  return ($rel -eq 'manifest.json')
}

function Get-Sha256Hex([string]$path) {
  # SHA-256 through .NET instead of Get-FileHash: hashing must not depend on
  # module autoload (same reason as the installer).
  $sha = [System.Security.Cryptography.SHA256]::Create()
  $fs = [System.IO.File]::OpenRead($path)
  try { $bytes = $sha.ComputeHash($fs) } finally { $fs.Dispose(); $sha.Dispose() }
  return ([System.BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
}

function Get-TreeHash([string]$packageDir) {
  # CANONICAL tree hash (D-052) -- identical algorithm to install-bhkit.ps1:
  # skip __pycache__/ components, *.pyc files and the ROOT manifest.json;
  # "<relpath> <sha256>" lines sorted ordinal, joined '\n', hashed as UTF-8.
  if (-not (Test-Path -LiteralPath $packageDir -PathType Container)) {
    throw "tree hash: package dir missing: '$packageDir'."
  }
  $root = Get-CanonicalPath $packageDir
  $files = @(Get-ChildItem -LiteralPath $root -Recurse -File)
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

function Get-RelativePath([string]$fromDir, [string]$toPath) {
  $u1 = New-Object System.Uri(($fromDir.TrimEnd('\') + '\'))
  $u2 = New-Object System.Uri($toPath)
  $rel = [Uri]::UnescapeDataString($u1.MakeRelativeUri($u2).ToString())
  if ($rel -match ':') { return $toPath }
  return ($rel -replace '/', '\')
}

function Get-TreeHashDiff([string]$srcPkg, [string]$dstPkg) {
  # Short drift report for the hash-mismatch refusal.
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
    if ((Get-Sha256Hex $src[$k].FullName) -ne (Get-Sha256Hex $dst[$k].FullName)) {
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

function Get-LeaseDbPath {
  # Same resolution as the kit and the installer:
  # BH_LEASE_DB > HERMES_HOME > <lib>\..\state.
  if ($env:BH_LEASE_DB) { return $env:BH_LEASE_DB }
  if ($env:HERMES_HOME) { return (Join-Path $env:HERMES_HOME 'state\bhkit-lease.sqlite') }
  $home = Split-Path $LibDir -Parent   # <hermes>\lib -> <hermes>
  return (Join-Path $home 'state\bhkit-lease.sqlite')
}

function Read-VerdictLine($out) {
  # First stdout line that parses as a T-245 verdict JSON object, else $null.
  foreach ($line in @($out)) {
    try { $j = "$line" | ConvertFrom-Json -ErrorAction Stop } catch { continue }
    if ($null -ne $j -and $j.verdict) { return $j }
  }
  return $null
}

function Test-CollectableVerdict($verdict, [int]$code, [string]$fullDir) {
  # T-245 positive signal: exit 10 AND verdict 'collectable' AND the verdict's
  # release_dir resolves to the dir under review. Anything less is a keep.
  if ($code -ne 10 -or $null -eq $verdict) { return $false }
  if ($verdict.verdict -ne 'collectable' -or -not $verdict.release_dir) {
    return $false
  }
  try {
    return ([System.IO.Path]::GetFullPath([string]$verdict.release_dir) -eq $fullDir)
  } catch { return $false }
}

# --- lease registry lock ------------------------------------------------------
# The child below holds a BEGIN IMMEDIATE write transaction on the lease DB --
# exactly the lock lease.py takes for registry writes. Payload rule inherited
# from the installer: NO double-quote characters (PS 5.1 cannot escape them
# inside native arguments).
$script:LeaseLockPy = @'
import os, sqlite3, sys
db = sys.argv[1]
if not os.path.isfile(db):
    # opening a nonexistent path would CREATE the DB -- a mutation before any
    # check, and an empty registry reads as 'idle'. Never create: report and
    # let the caller skip the lock so drain can refuse on its own.
    print('NODB')
    sys.exit(4)
try:
    con = sqlite3.connect(db, timeout=10.0)
    con.execute('BEGIN IMMEDIATE')
except Exception as exc:
    print('LOCKFAIL ' + type(exc).__name__ + ': ' + str(exc))
    sys.exit(3)
print('LOCKED')
sys.stdout.flush()
sys.stdin.read()
'@

function Enter-RegistryLock([string]$db) {
  # Acquire the registry write lock via a held python child. Throws (refuses)
  # when the lock cannot be taken -- a second un-migrate mid-flight, a writer
  # holding the DB, or an un-runnable python all refuse identically.
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $script:PyExe
  $psi.Arguments = '-B -u -c "' + $script:LeaseLockPy + '" "' + $db + '"'
  $psi.RedirectStandardInput = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.UseShellExecute = $false
  $p = [System.Diagnostics.Process]::Start($psi)
  $task = $p.StandardOutput.ReadLineAsync()
  $ready = $false
  try { $ready = $task.Wait(15000) } catch { $ready = $false }
  if ($ready -and $task.Result -eq 'LOCKED' -and -not $p.HasExited) {
    $script:LockProc = $p
    return
  }
  if ($ready -and $task.Result -eq 'NODB') {
    # no registry file: nothing to lock -- drain will refuse on its own.
    try { $p.WaitForExit() } catch { }
    try { $p.Dispose() } catch { }
    $script:LockSkipped = 'no-db'
    return
  }
  $detail = ''
  if ($ready -and $task.Result) { $detail = $task.Result }
  try { if (-not $p.HasExited) { $p.Kill() } } catch { }
  try { $p.WaitForExit() } catch { }
  $err = ''
  try { $err = ($p.StandardError.ReadToEnd()).Trim() } catch { }
  try { $p.Dispose() } catch { }
  if (-not $detail -and $err) { $detail = ($err -split "`n")[0] }
  if (-not $detail) { $detail = 'no LOCKED signal (lock helper died)' }
  throw "un-migrate refused: could not acquire the lease-registry lock at '$db' ($detail) -- another un-migrate or lease writer may be mid-flight."
}

function Exit-RegistryLock {
  if ($null -eq $script:LockProc) { return }
  try { $script:LockProc.StandardInput.Close() } catch { }
  try {
    if (-not $script:LockProc.WaitForExit(5000)) { $script:LockProc.Kill() }
  } catch { }
  try { $script:LockProc.Dispose() } catch { }
  $script:LockProc = $null
}

function Test-DirIdle([string]$dir, [string]$db) {
  # Drain oracle: the dir's OWN bhkit\lease.py answers first; the repo copy
  # (always verdict-capable) answers for dirs that ship no lease.py -- the
  # same fallback MigrateLegacy uses. First verdict-capable answer wins.
  $script:DrainWhy = 'no verdict-capable lease.py'
  $full = [System.IO.Path]::GetFullPath($dir)
  foreach ($cli in @((Join-Path $dir 'bhkit\lease.py'),
                     (Join-Path $RepoRoot 'kit\bhkit\lease.py'))) {
    if (-not (Test-Path -LiteralPath $cli -PathType Leaf)) { continue }
    $global:LASTEXITCODE = 0
    $prevEA = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
      $out = & $script:PyExe $cli --db $db --verdict-token release-in-use $dir 2>$null
      $code = $LASTEXITCODE
    } catch {
      $out = $null
      $code = -1
    } finally {
      $ErrorActionPreference = $prevEA
    }
    $vj = Read-VerdictLine $out
    if ($null -eq $vj -and $code -ne 10) { continue }
    if (Test-CollectableVerdict $vj $code $full) { return $true }
    if ($vj -and $vj.reason) { $script:DrainWhy = [string]$vj.reason }
    else { $script:DrainWhy = "no collectable verdict (exit $code)" }
    break   # a verdict-capable lease.py answered -- trust it
  }
  return $false
}

function Copy-IntoTarget([string]$src, [string]$dest) {
  # Swap primitive: copy to a same-dir temp name, then File.Replace (dest
  # exists, atomic on NTFS) or File.Move (dest absent), with the installer's
  # bounded backoff for readers holding the destination open.
  $tmpNew = "$dest.unmig-new"
  $bak = "$dest.unmig-bak"
  Copy-Item -LiteralPath $src -Destination $tmpNew -Force
  foreach ($ms in @(100, 200, 400, 800, 1200, 1600, 2400, 3200)) {
    try {
      if (Test-Path -LiteralPath $dest -PathType Leaf) {
        [System.IO.File]::Replace($tmpNew, $dest, $bak)
        if (Test-Path -LiteralPath $bak -PathType Leaf) {
          Remove-Item -LiteralPath $bak -Force
        }
      } else {
        [System.IO.File]::Move($tmpNew, $dest)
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

function Restore-FromSnapshot {
  # Post-swap failure: put every pre-swap item back into <TargetDir>. The
  # snapshot holds ALL of the target's previous content, so clearing the dir
  # (except the staging dir itself) then copying back is exact.
  $snapT = Join-Path $script:Staging 'snapshot\target'
  foreach ($item in @(Get-ChildItem -LiteralPath $TargetDir -Force)) {
    if ($item.Name -eq $stageLeaf) { continue }
    Remove-Item -LiteralPath $item.FullName -Recurse -Force
  }
  foreach ($item in @(Get-ChildItem -LiteralPath $snapT -Force)) {
    Copy-Item -LiteralPath $item.FullName -Destination $TargetDir -Recurse -Force
  }
}

function Exit-Late([string]$why) {
  # Post-smoke failure: the flat install is already live and verified --
  # never "un-rescue" it. Report the half-done state and exit non-zero.
  if ($script:Staging -and (Test-Path -LiteralPath $script:Staging)) {
    try { Remove-Item -LiteralPath $script:Staging -Recurse -Force } catch { }
  }
  Write-Host "un-migrate INCOMPLETE: $why"
  Write-Host "The flat install at '$TargetDir' is in place and passed the smoke import; finish the remaining step manually."
  exit 1
}

# --- resolve layout -----------------------------------------------------------
# Canonicalize ONCE: Get-ChildItem always returns long names, so an 8.3-spelled
# -TargetDir would silently miss every substring compare below (the installer's
# Get-SourceFiles learned this the hard way on CI temp paths).
try { $TargetDir = Get-CanonicalPath $TargetDir } catch {
  throw "un-migrate refused: target dir '$TargetDir' does not exist -- nothing to un-migrate."
}
$LibDir = Split-Path $TargetDir -Parent
if ([string]::IsNullOrWhiteSpace($ReleasesDir)) {
  $ReleasesDir = Join-Path $LibDir 'bhkit-releases'
}
if ([string]::IsNullOrWhiteSpace($CurrentFile)) {
  $CurrentFile = Join-Path $TargetDir 'current.json'
}
$PinsFile = Join-Path $LibDir 'bhkit-pins.json'

# Python for lock/drain/smoke children (param > BH_PYTHON > PATH). No python
# -> refuse BEFORE touching anything: a rescue path that cannot verify is
# worse than none.
if (-not $PythonExe -and $env:BH_PYTHON -and (Test-Path $env:BH_PYTHON)) {
  $PythonExe = $env:BH_PYTHON
}
if (-not $PythonExe) {
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd) { $PythonExe = $cmd.Source }
}
if (-not $PythonExe) {
  throw "un-migrate refused: no python found (set -PythonExe or BH_PYTHON) -- lock/drain/smoke steps are mandatory."
}
$script:PyExe = $PythonExe
$env:PYTHONIOENCODING = 'utf-8'

# --- read the pointer (read-only; refusals here change nothing) ---------------
if (-not (Test-Path -LiteralPath $CurrentFile -PathType Leaf)) {
  throw "un-migrate refused: current.json missing at '$CurrentFile' -- not a manifest-based install."
}
try {
  $cur = Get-Content -LiteralPath $CurrentFile -Raw -Encoding UTF8 | ConvertFrom-Json -ErrorAction Stop
} catch {
  throw "un-migrate refused: current.json corrupt at '$CurrentFile' ($($_.Exception.Message))."
}
$rid = [string]$cur.release_id
$wantHash = [string]$cur.tree_hash
$relPointer = [string]$cur.release_dir
if (-not $rid -or -not $wantHash -or -not $relPointer) {
  throw "un-migrate refused: current.json at '$CurrentFile' is missing release_id/tree_hash/release_dir keys."
}
if (-not $rid -or $wantHash -notmatch '^[0-9a-fA-F]{64}$') {
  throw "un-migrate refused: current.json tree_hash is not 64 hex chars ('$wantHash')."
}
$ActiveDir = $relPointer
if (-not [System.IO.Path]::IsPathRooted($ActiveDir)) {
  $ActiveDir = Join-Path (Split-Path $CurrentFile -Parent) $ActiveDir
}
$ActiveDir = [System.IO.Path]::GetFullPath($ActiveDir)
$ActivePkg = Join-Path $ActiveDir 'bhkit'
if (-not (Test-Path -LiteralPath $ActivePkg -PathType Container)) {
  throw "un-migrate refused: active release dir '$ActiveDir' has no bhkit package -- nothing honest to flatten from."
}

$InitPath = Join-Path $TargetDir '__init__.py'
if ((Test-Path -LiteralPath $InitPath -PathType Leaf) -and
    ((Get-Content -LiteralPath $InitPath -Raw -Encoding UTF8) -notmatch 'bhkit shim')) {
  throw "un-migrate refused: '$TargetDir' already looks flat (non-shim __init__.py) -- inspect manually."
}

# mid-flight deploy artifacts -> refuse (a deploy scratch dir or a staged
# pointer means an install may be writing right now; the operator re-runs
# after it finishes or cleans the scratch itself).
if (Test-Path -LiteralPath $ReleasesDir -PathType Container) {
  $staleSt = @(Get-ChildItem -LiteralPath $ReleasesDir -Directory -Filter '.staging-*' -ErrorAction SilentlyContinue)
  if ($staleSt) {
    throw "un-migrate refused: installer staging dir '$($staleSt[0].FullName)' present -- a deploy may be mid-flight; re-run after it finishes or clean the .staging-* dir."
  }
}
if (Test-Path -LiteralPath "$CurrentFile.staged" -PathType Leaf) {
  throw "un-migrate refused: '$CurrentFile.staged' present -- a deploy may be mid-flight; inspect or remove the staged pointer first."
}

# dirs the run touches: the flat target plus every release-shaped dir under
# the releases root (the whole root is renamed at the end). The active slot
# is added explicitly in case current.json points outside ReleasesDir.
$drainDirs = @{}
foreach ($d in @($TargetDir, $ActiveDir)) {
  try { $drainDirs[(Get-CanonicalPath $d)] = $true } catch { $drainDirs[$d] = $true }
}
if (Test-Path -LiteralPath $ReleasesDir -PathType Container) {
  foreach ($d in @(Get-ChildItem -LiteralPath $ReleasesDir -Recurse -Directory -Force)) {
    if (Test-Path -LiteralPath (Join-Path $d.FullName 'bhkit') -PathType Container) {
      try { $drainDirs[(Get-CanonicalPath $d.FullName)] = $true }
      catch { $drainDirs[$d.FullName] = $true }
    }
  }
}
$drainList = @($drainDirs.Keys | Sort-Object)
$flatCount = @(Get-ChildItem -LiteralPath $ActivePkg -Recurse -File).Count

# --- -DryRun: print the plan, write nothing -----------------------------------
if ($DryRun) {
  $stamp = [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmssfff') + "-$PID"
  Write-Output "DRY-RUN un-migrate plan (no writes):"
  Write-Output "  lock     : BEGIN IMMEDIATE on lease registry $(Get-LeaseDbPath)"
  Write-Output "  drain    : release-in-use verdict required for $($drainList.Count) dir(s):"
  foreach ($d in $drainList) { Write-Output "               $d" }
  Write-Output "  snapshot : current.json + target files + '$ActiveDir' -> '$TargetDir\unmigrate-staging-$stamp'"
  Write-Output "  build    : flat tree from '$ActivePkg' ($flatCount files)"
  Write-Output "  verify   : staged flat tree hash must equal $wantHash"
  Write-Output "  swap     : staged files -> '$TargetDir' (temp copy + rename per file)"
  Write-Output "  smoke    : python -c ""import bhkit"" with sys.path on '$LibDir'"
  Write-Output "  cleanup  : delete '$CurrentFile' pointer artifacts;"
  Write-Output "             rename '$PinsFile' -> bhkit-pins-unmigrated-$stamp.json (kept)"
  Write-Output "             rename '$ReleasesDir' -> bhkit-releases-unmigrated-$stamp (kept)"
  Write-Output "DRY-RUN complete: 0 files written."
  exit 0
}

$stamp = [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmssfff') + "-$PID"
$stageLeaf = "unmigrate-staging-$stamp"
$script:Staging = Join-Path $TargetDir $stageLeaf
$script:LockProc = $null
$script:DrainWhy = ''

try {
  # --- 1. lock ---------------------------------------------------------------
  $db = Get-LeaseDbPath
  $script:LockSkipped = $null
  Enter-RegistryLock $db
  if ($script:LockSkipped) {
    Write-Output "lock: no lease registry at $db -- nothing to lock; drain decides"
  } else {
    Write-Output "lock: lease registry write lock held ($db)"
  }

  # --- 2. drain ---------------------------------------------------------------
  # Every touched dir must prove idle; "unknown" refuses (T-244/T-246).
  foreach ($d in $drainList) {
    if (-not (Test-DirIdle $d $db)) {
      throw "un-migrate refused: cannot prove '$d' is idle ($script:DrainWhy) -- drain first, then re-run."
    }
    Write-Output "drain: $d idle (positive collectable verdict)"
  }

  # --- 3. snapshot ------------------------------------------------------------
  # Dead-run leftovers in our own scratch namespace are safe to scrub before
  # staging (same rule as the installer's .staging-* cleanup): anything under
  # unmigrate-staging-* is ours by construction, never live content.
  Get-ChildItem -LiteralPath $TargetDir -Directory -Filter 'unmigrate-staging-*' -ErrorAction SilentlyContinue |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force }
  $snapTarget = Join-Path $script:Staging 'snapshot\target'
  $null = New-Item -ItemType Directory -Path $snapTarget -Force
  foreach ($item in @(Get-ChildItem -LiteralPath $TargetDir -Force)) {
    if ($item.FullName -eq $script:Staging) { continue }
    Copy-Item -LiteralPath $item.FullName -Destination $snapTarget -Recurse -Force
  }
  $snapRel = Join-Path $script:Staging 'snapshot\release'
  Copy-Item -LiteralPath $ActiveDir -Destination $snapRel -Recurse -Force
  $snapMeta = [ordered]@{
    release_id   = $rid
    version      = [string]$cur.version
    release_dir  = $ActiveDir
    tree_hash    = $wantHash
    snapshotted  = (Get-Date -Format 'o')
    snapshotted_by = 'unmigrate-bhkit.ps1'
  }
  [System.IO.File]::WriteAllText((Join-Path $script:Staging 'snapshot\plan.json'),
    ($snapMeta | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))
  Write-Output "snapshot: target files + active release copied under $script:Staging"

  # --- 4. build flat from the active slot -------------------------------------
  $flat = Join-Path $script:Staging 'flat'
  Copy-Item -LiteralPath $ActivePkg -Destination $flat -Recurse -Force
  $flatInit = Join-Path $flat '__init__.py'
  if (-not (Test-Path -LiteralPath $flatInit -PathType Leaf)) {
    throw "un-migrate refused: staged flat tree has no __init__.py -- the active slot is not a package."
  }
  if ((Get-Content -LiteralPath $flatInit -Raw -Encoding UTF8) -match 'bhkit shim') {
    throw "un-migrate refused: active slot's __init__.py is itself a shim -- refusing to flatten a shim."
  }

  # --- 5. verify hash -----------------------------------------------------------
  $flatHash = Get-TreeHash $flat
  if ($flatHash -ne $wantHash) {
    $diag = Get-TreeHashDiff $ActivePkg $flat
    throw "un-migrate refused: staged flat hash $flatHash != current.json tree_hash $wantHash.$diag"
  }
  Write-Output "verify: staged flat hash matches current.json ($wantHash)"

  # --- 6. swap ------------------------------------------------------------------
  $swapped = 0
  foreach ($f in @(Get-ChildItem -LiteralPath $flat -Recurse -File)) {
    $rel = $f.FullName.Substring($flat.Length).TrimStart('\', '/')
    $dest = Join-Path $TargetDir $rel
    $destDir = Split-Path $dest -Parent
    if (-not (Test-Path -LiteralPath $destDir)) {
      $null = New-Item -ItemType Directory -Path $destDir -Force
    }
    if (-not (Copy-IntoTarget $f.FullName $dest)) {
      try { Restore-FromSnapshot } catch {
        Write-Host "restore WARNING: $($_.Exception.Message)"
      }
      throw "un-migrate failed mid-swap at '$rel' (destination held open) -- pre-swap state restored."
    }
    $swapped++
  }
  Write-Output "swap: $swapped file(s) placed into $TargetDir"

  # --- 7. smoke -------------------------------------------------------------------
  $script:SmokePy = @'
import os, sys
sys.dont_write_bytecode = True
lib = os.path.abspath(sys.argv[1])
target = os.path.normcase(os.path.abspath(sys.argv[2]))
want_ver = sys.argv[3] if len(sys.argv) > 3 else None
sys.path.insert(0, lib)
try:
    import bhkit
except Exception as exc:
    print('SMOKE FAIL: import bhkit raised %r' % (exc,))
    sys.exit(1)
bf = os.path.normcase(os.path.abspath(getattr(bhkit, '__file__', '') or ''))
if not bf.startswith(target + os.sep):
    print('SMOKE FAIL: bhkit.__file__ %r not under %r' % (bf, target))
    sys.exit(1)
ver = getattr(bhkit, '__version__', None)
if want_ver and ver != want_ver:
    print('SMOKE FAIL: __version__ %r != %r' % (ver, want_ver))
    sys.exit(1)
print('SMOKE PASS bhkit %s @ %s' % (ver, bf))
'@
  $prevEA = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  $global:LASTEXITCODE = 0
  try {
    $smokeOut = & $script:PyExe -B -c $script:SmokePy $LibDir $TargetDir ([string]$cur.version) 2>&1
    $smokeRc = $LASTEXITCODE
  } catch {
    $smokeOut = @("smoke child crashed: $($_.Exception.Message)")
    $smokeRc = -1
  } finally {
    $ErrorActionPreference = $prevEA
  }
  foreach ($line in @($smokeOut)) { Write-Host "smoke: $line" }
  $smokeOk = ($smokeRc -eq 0)
  # TEST-ONLY hook -- never set outside tests.
  if ($env:BHKIT_TEST_FAIL_UNMIGRATE -eq 'smoke') { $smokeOk = $false }
  if (-not $smokeOk) {
    try { Restore-FromSnapshot } catch {
      Write-Host "restore WARNING: $($_.Exception.Message)"
    }
    throw "un-migrate failed: smoke import did not pass (exit $smokeRc) -- pre-swap state restored."
  }

  # --- 8. remove manifest/state + rename versioned releases ---------------------
  # The flat install is now live. From here on there is no restore -- only
  # honest reporting (Exit-Late).
  try {
    $curNow = Get-Content -LiteralPath $CurrentFile -Raw -Encoding UTF8 | ConvertFrom-Json -ErrorAction Stop
  } catch { $curNow = $null }
  if ($null -eq $curNow -or [string]$curNow.release_id -ne $rid) {
    Exit-Late "current.json changed mid-run (expected release_id '$rid') -- another deploy landed while un-migrating; the pointer was NOT removed."
  }
  foreach ($p in @($CurrentFile, "$CurrentFile.staged", "$CurrentFile.bak")) {
    if (Test-Path -LiteralPath $p -PathType Leaf) {
      Remove-Item -LiteralPath $p -Force
    }
  }
  Write-Output "cleanup: removed current.json pointer state from $TargetDir"

  if (Test-Path -LiteralPath $PinsFile -PathType Leaf) {
    $pinsKept = Join-Path $LibDir "bhkit-pins-unmigrated-$stamp.json"
    try {
      [System.IO.File]::Move($PinsFile, $pinsKept)
      Write-Output "cleanup: pins kept at $pinsKept"
    } catch {
      Write-Warning "could not rename pins file '$PinsFile' ($($_.Exception.Message)) -- leaving it in place"
    }
  }

  if (Test-Path -LiteralPath $ReleasesDir -PathType Container) {
    $kept = Join-Path $LibDir "bhkit-releases-unmigrated-$stamp"
    try {
      [System.IO.Directory]::Move($ReleasesDir, $kept)
      Write-Output "cleanup: releases kept at $kept"
    } catch {
      Exit-Late "could not rename '$ReleasesDir' to '$kept' ($($_.Exception.Message))."
    }
  } else {
    Write-Output "cleanup: no releases dir at $ReleasesDir -- nothing to rename"
  }

  # staging is our own scratch; the run is complete so it leaves with us.
  try { Remove-Item -LiteralPath $script:Staging -Recurse -Force } catch {
    Write-Warning "could not remove staging dir '$script:Staging' ($($_.Exception.Message))"
  }
  Write-Output "un-migrated bhkit $([string]$cur.version) ($rid) -> flat install at $TargetDir"
} catch {
  # Pre-swap and restored failures land here: scrub our own scratch so a
  # refusal leaves the install byte-identical, then report.
  if ($script:Staging -and (Test-Path -LiteralPath $script:Staging)) {
    try { Remove-Item -LiteralPath $script:Staging -Recurse -Force } catch { }
  }
  throw
} finally {
  Exit-RegistryLock
}
exit 0
