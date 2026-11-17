# tests/gc_contract_probe.ps1 -- T-245 + T-245b oracle harness for installer GC.
#
# Extracts the REAL functions from scripts/install-bhkit.ps1 (sliced out of
# the script text, then Invoke-Expression'd -- the same code the installer
# runs, not a copy) and drives Invoke-ReleaseGC against synthetic release
# layouts under %TEMP%. No mocks inside the GC decision; the only fakes are
# the filesystem layout, pre-T-245 lease.py stubs, a deliberately broken
# python path, and a mutant lease.py for the sensitivity control.
#
#   pwsh -NoProfile -File tests/gc_contract_probe.ps1
#       [-Scenario <name>] [-Python <exe>] [-Installer <path>]
#       [-LeasePy <path>] [-RaceRounds 300] [-NoRace] [-NoSensitivity]
#       [-NoMatrix22] [-NoPurge] [-NoPositive]
#
# T-245b layout: release X is held by a live sentinel process (real lease
# rows + cwd/open file inside X); release Y is truly idle. Every run must
# quarantine Y (positive control) while X is never moved/deleted.
#
# Each scenario prints "SCENARIO <name>: PASS -- <detail>" or FAIL; exit 0
# only when every selected scenario passes.

param(
  [string]$Scenario = 'all',
  [string]$Python = '',
  [string]$Installer = '',
  [string]$LeasePy = '',
  [int]$RaceRounds = 300,
  [switch]$NoRace,
  [switch]$NoSensitivity,
  [switch]$NoMatrix22,
  [switch]$NoPurge,
  [switch]$NoPositive
)
$ErrorActionPreference = 'Stop'

$script:RepoRoot = Split-Path $PSScriptRoot
if (-not $Installer) { $Installer = Join-Path $script:RepoRoot 'scripts\install-bhkit.ps1' }
$script:RepoLease = if ($LeasePy) { $LeasePy } else { Join-Path $script:RepoRoot 'kit\bhkit\lease.py' }
$script:TmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("gc245b-" + [guid]::NewGuid().ToString('n').Substring(0, 12))
$null = New-Item -ItemType Directory -Path $script:TmpDir -Force
if (-not $Python) {
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd) { $Python = $cmd.Source }
}
if (-not $Python) { Write-Host 'HARNESS FAIL: no python found'; exit 2 }
if (-not (Test-Path -LiteralPath $script:RepoLease -PathType Leaf)) {
  Write-Host "HARNESS FAIL: repo lease.py missing at $script:RepoLease"; exit 2
}
$script:PyExe = $Python
$script:Sent = $null
$script:Locker = $null

# --- load the real functions from the installer --------------------------------
$script:InstallerSrc = Get-Content -LiteralPath $Installer -Raw -Encoding UTF8

function Import-InstallerFunctions([string]$src, [string[]]$names, [switch]$Optional) {
  # Slice `function NAME { ... }` blocks out of installer text and eval them.
  # Missing names are fatal unless -Optional (old installers lack the
  # T-245b quarantine helpers). Invoke-Expression defines in THIS function's
  # scope, so each def is promoted to script: scope -- Invoke-Gc resolves
  # Invoke-ReleaseGC at script scope and must see whichever installer
  # variant was imported most recently (the 2x2 matrix swaps them).
  foreach ($fn in $names) {
    $m = [regex]::Match($src, "(?ms)^function\s+$fn\b.*?^}")
    if (-not $m.Success) {
      if ($Optional) { continue }
      Write-Host "HARNESS FAIL: cannot extract $fn from installer"; exit 2
    }
    Invoke-Expression $m.Value
    $fi = Get-Item -Path "function:$fn" -ErrorAction SilentlyContinue
    if ($fi) { Set-Item -Path "function:script:$fn" -Value $fi.ScriptBlock }
  }
}

$script:FnNames = @('Test-IsRootArtifact', 'Get-TreeHash', 'Read-Pins',
  'Remove-Staging', 'Quarantine-Release', 'Remove-Release',
  'Invoke-QuarantinePurge', 'Read-VerdictLine', 'Test-CollectableVerdict',
  'Invoke-ReleaseGC')
Import-InstallerFunctions $script:InstallerSrc $script:FnNames

# --- git-sourced reference copies (old installer / old lease.py) ---------------
function Get-GitFile([string]$revPath, [string]$dest) {
  # cmd /c redirect keeps git's raw bytes -- a PowerShell `>` would re-encode
  # (UTF-16 under powershell.exe 5.1) and corrupt the .py/.ps1 payloads.
  cmd /c "git -C `"$script:RepoRoot`" show $revPath > `"$dest`" 2>nul"
  if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $dest -PathType Leaf) `
      -or (Get-Item -LiteralPath $dest).Length -eq 0) {
    return $null
  }
  return $dest
}
$script:LeaseOld244 = Get-GitFile '6e156b3:kit/bhkit/lease.py' `
  (Join-Path $script:TmpDir 'lease-6e156b3.py')      # T-244: 0/1 contract, no verdict token
$script:LeaseOld219 = Get-GitFile '45ec2da:kit/bhkit/lease.py' `
  (Join-Path $script:TmpDir 'lease-45ec2da.py')      # T-219a original (~0.5.0 era)
$script:InstallerOldPath = Join-Path $script:TmpDir 'install-bhkit-old.ps1'
$script:InstallerOldSrc = $null
# Pinned to d73d027 (T-245 verdict installer, pre-quarantine): a REAL previous
# installer -- it deletes in place via Remove-Release and has no Quarantine-*
# functions, so the 2x2 "old installer" cells genuinely differ from the new
# one. HEAD would be the same file as the worktree installer and the cells
# would measure nothing.
if (Get-GitFile 'd73d027:scripts/install-bhkit.ps1' $script:InstallerOldPath) {
  $script:InstallerOldSrc = Get-Content -LiteralPath $script:InstallerOldPath -Raw -Encoding UTF8
}

# Mutant lease.py for the sensitivity control: the T-244 fail-closed fix
# reverted -- an unreadable registry now reads as "not in use". One surgical
# patch; if the anchor is absent the mutant cannot be built and the control
# reports SKIP rather than fake a pass.
$script:LeaseMutantPath = Join-Path $script:TmpDir 'lease-mutant.py'
$mutSrc = [System.IO.File]::ReadAllText($script:RepoLease)
$mutSrc = $mutSrc -replace 'unreadable = \{"in_use": True', 'unreadable = {"in_use": False'
if ($mutSrc -ne [System.IO.File]::ReadAllText($script:RepoLease)) {
  [System.IO.File]::WriteAllText($script:LeaseMutantPath, $mutSrc,
    (New-Object System.Text.UTF8Encoding($false)))
} else { $script:LeaseMutantPath = $null }

# --- sentinel process ----------------------------------------------------------
$script:SentinelPy = Join-Path $script:TmpDir 'sentinel.py'
@'
import importlib.util, os, sys, time
lease_path, db, rel, status_path, movable = sys.argv[1:6]
movable = (movable == '1')
os.environ['BH_LEASE_DB'] = db
os.environ['BH_RELEASE_DIR'] = rel
os.environ['BH_VERSION'] = 'sentinel'
spec = importlib.util.spec_from_file_location('slease', lease_path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
r = m.lease_acquire('sentinel', ttl=300)
if not r.get('ok'):
    raise SystemExit('lease_acquire failed: %r' % (r,))
try:
    m.registry_register(version='sentinel', release_dir=rel)
except Exception:
    pass
if not movable:
    sub = os.path.join(rel, 'hold')
    os.makedirs(sub, exist_ok=True)
    os.chdir(sub)
    fh = open(os.path.join(rel, 'held.bin'), 'wb')
    fh.write(b'sentinel')
    fh.flush()
while True:
    try:
        os.getcwd()
        if not movable:
            with open(os.path.join(rel, 'held.bin'), 'rb') as f:
                f.read(1)
        st = 'OK'
    except Exception as e:
        st = 'BROKEN:%s' % e
    try:
        with open(status_path, 'w') as f:
            f.write(st)
    except Exception:
        pass
    time.sleep(0.5)
'@ | Set-Content -LiteralPath $script:SentinelPy -Encoding UTF8

function Start-Sentinel([string]$root, [string]$db, [string]$relDir, [switch]$Movable) {
  $status = Join-Path $root ("sentinel-status-" + [guid]::NewGuid().ToString('n').Substring(0, 8) + '.txt')
  $mov = if ($Movable) { '1' } else { '0' }
  $argList = @(
    ('"{0}"' -f $script:SentinelPy),
    ('"{0}"' -f $script:RepoLease), ('"{0}"' -f $db), ('"{0}"' -f $relDir),
    ('"{0}"' -f $status), $mov
  ) -join ' '
  $p = Start-Process -FilePath $Python -ArgumentList $argList `
    -WorkingDirectory $root -PassThru -WindowStyle Hidden
  return @{ proc = $p; status = $status }
}

function Wait-Sentinel($s, [int]$timeoutSec = 30) {
  $dl = (Get-Date).AddSeconds($timeoutSec)
  while ((Get-Date) -lt $dl) {
    if ($s.proc.HasExited) { return $false }
    if ((Test-Path -LiteralPath $s.status -PathType Leaf) -and
        ((Get-Content -LiteralPath $s.status -Raw) -match 'OK')) { return $true }
    Start-Sleep -Milliseconds 200
  }
  return $false
}

function Stop-Sentinel($s) {
  if ($null -eq $s) { return }
  try { if (-not $s.proc.HasExited) { $s.proc.Kill() } } catch {}
  try { $s.proc.WaitForExit(5000) | Out-Null } catch {}
}

# --- layout + db helpers -------------------------------------------------------
function New-GcLayout([string]$root, [string]$leaseSrc) {
  # Legacy T-245 layout: candidate (oldest) + active + prev; keep floor = 2.
  $lib = Join-Path $root 'lib'
  $script:ReleasesDir = Join-Path $lib 'bhkit-releases'
  $script:PinsFile = Join-Path $lib 'bhkit-pins.json'
  $script:KeepReleases = 2
  $null = New-Item -ItemType Directory -Path $script:ReleasesDir -Force
  $cand = Join-Path $script:ReleasesDir '0.5.0+aaaa0000'
  $act  = Join-Path $script:ReleasesDir '9.9.9+active00'
  $prv  = Join-Path $script:ReleasesDir '9.9.8+prev0000'
  foreach ($x in @($cand, $act, $prv)) {
    $null = New-Item -ItemType Directory -Path (Join-Path $x 'bhkit') -Force
  }
  if ($leaseSrc) {
    Copy-Item -LiteralPath $leaseSrc -Destination (Join-Path $cand 'bhkit\lease.py')
  }
  (Get-Item -LiteralPath $cand).CreationTime = (Get-Date).AddDays(-3)
  (Get-Item -LiteralPath $prv).CreationTime  = (Get-Date).AddDays(-2)
  (Get-Item -LiteralPath $act).CreationTime  = (Get-Date).AddDays(-1)
  return @{ cand = $cand; act = $act; prv = $prv }
}

function New-GcLayoutXY([string]$root, [string]$xLeasePy, [string]$yLeasePy) {
  # T-245b layout: X (sentinel-held, oldest) + Y (idle) + active + prev.
  # keep floor = 2 -> GC must weigh both X and Y.
  $lib = Join-Path $root 'lib'
  $script:ReleasesDir = Join-Path $lib 'bhkit-releases'
  $script:PinsFile = Join-Path $lib 'bhkit-pins.json'
  $script:KeepReleases = 2
  $null = New-Item -ItemType Directory -Path $script:ReleasesDir -Force
  $x   = Join-Path $script:ReleasesDir '0.5.0+xxxx1111'
  $y   = Join-Path $script:ReleasesDir '0.4.0+yyyy2222'
  $act = Join-Path $script:ReleasesDir '9.9.9+active00'
  $prv = Join-Path $script:ReleasesDir '9.9.8+prev0000'
  foreach ($d in @($x, $y, $act, $prv)) {
    $null = New-Item -ItemType Directory -Path (Join-Path $d 'bhkit') -Force
  }
  if ($xLeasePy) { Copy-Item -LiteralPath $xLeasePy -Destination (Join-Path $x 'bhkit\lease.py') }
  if ($yLeasePy) { Copy-Item -LiteralPath $yLeasePy -Destination (Join-Path $y 'bhkit\lease.py') }
  (Get-Item -LiteralPath $x).CreationTime   = (Get-Date).AddDays(-4)
  (Get-Item -LiteralPath $y).CreationTime   = (Get-Date).AddDays(-3)
  (Get-Item -LiteralPath $prv).CreationTime = (Get-Date).AddDays(-2)
  (Get-Item -LiteralPath $act).CreationTime = (Get-Date).AddDays(-1)
  return @{ x = $x; y = $y; act = $act; prv = $prv }
}

function New-LeaseDb([string]$db) {
  # a real, readable sqlite file with an EMPTY registry (schema is what
  # lease.py would have created; _connect tops it up at open time)
  $dir = Split-Path $db -Parent
  $null = New-Item -ItemType Directory -Path $dir -Force
  & $script:PyExe -c 'import sqlite3,sys;con=sqlite3.connect(sys.argv[1]);con.execute(''CREATE TABLE IF NOT EXISTS registry(pid INTEGER PRIMARY KEY,version TEXT,release_dir TEXT,heartbeat REAL NOT NULL,started_at REAL NOT NULL)'');con.commit();con.close()' $db 2>$null
  if ($LASTEXITCODE -ne 0) { throw "harness: cannot create lease db $db" }
}

function Add-RegistryRow([string]$db, [int]$rowPid, [string]$dir, [double]$age = 0) {
  & $script:PyExe -c 'import sqlite3,sys,time;con=sqlite3.connect(sys.argv[1]);con.execute(''INSERT OR REPLACE INTO registry VALUES(?,?,?,?,?)'',(int(sys.argv[2]),''t245'',sys.argv[3],time.time()-float(sys.argv[4]),time.time()));con.commit();con.close()' $db $rowPid $dir $age 2>$null
  if ($LASTEXITCODE -ne 0) { throw "harness: cannot insert registry row" }
}

function Set-RegistryHeartbeat([string]$db, [int]$rowPid, [double]$hbEpoch) {
  & $script:PyExe -c 'import sqlite3,sys;con=sqlite3.connect(sys.argv[1]);con.execute(''UPDATE registry SET heartbeat=? WHERE pid=?'',(float(sys.argv[3]),int(sys.argv[2])));con.commit();con.close()' $db $rowPid $hbEpoch 2>$null
  if ($LASTEXITCODE -ne 0) { throw "harness: cannot update registry heartbeat" }
}

function Add-LeaseRow([string]$db, [string]$ownerRunId, [double]$expiresIn = 300, [string]$target = 't') {
  # leases(instance,target_id,epoch,owner_run_id,expires_at,depth,created_at
  # [,renewed_at]) -- named columns so the insert works on both the pre-T-252
  # 7-column table and the migrated 8-column one.
  & $script:PyExe -c 'import sqlite3,sys,time;con=sqlite3.connect(sys.argv[1]);con.execute(''INSERT OR REPLACE INTO leases(instance,target_id,epoch,owner_run_id,expires_at,depth,created_at) VALUES(?,?,?,?,?,?,?)'',(sys.argv[2],sys.argv[3],1,sys.argv[4],time.time()+float(sys.argv[5]),1,time.time()));con.commit();con.close()' $db 'inst' $target $ownerRunId $expiresIn
  if ($LASTEXITCODE -ne 0) { throw "harness: cannot insert lease row" }
}

function Write-OldLeasePy([string]$path) {
  # a pre-T-245 lease.py: argparse without --verdict-token -> exit 2 on the
  # flag; without it would answer the 0/1 contract (in_use=False -> exit 1).
  $py = @'
import argparse, json, sys
ap = argparse.ArgumentParser(prog="bhkit.lease")
ap.add_argument("--db", default=None)
sub = ap.add_subparsers(dest="cmd", required=True)
riu = sub.add_parser("release-in-use")
riu.add_argument("release_dir")
args = ap.parse_args()
print(json.dumps({"in_use": False, "pids": [], "release_dir": args.release_dir}))
sys.exit(1)
'@
  [System.IO.File]::WriteAllText($path, $py, (New-Object System.Text.UTF8Encoding($false)))
}

function Write-BrokenLeasePy([string]$path) {
  # a lease.py that cannot even be imported -> python exits 1, no verdict.
  [System.IO.File]::WriteAllText($path, "import no_such_module_xyz_245b`n",
    (New-Object System.Text.UTF8Encoding($false)))
}

function Invoke-Gc($layout) {
  # run the real GC; capture Write-Host (6), Write-Warning (3) and errors.
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  $msgs = @(Invoke-ReleaseGC ([System.IO.Path]::GetFullPath($layout.act)) `
            ([System.IO.Path]::GetFullPath($layout.prv)) *>&1 |
            ForEach-Object { "$_" })
  $sw.Stop()
  return @{ msgs = $msgs; secs = $sw.Elapsed.TotalSeconds }
}

function Get-GcSummary($msgs) {
  foreach ($m in @($msgs)) {
    if ($m -match 'quarantined=(\d+)\s+purged=(\d+)\s+kept=(\d+)') {
      return @{ q = [int]$Matches[1]; p = [int]$Matches[2]; k = [int]$Matches[3] }
    }
  }
  return $null
}

function Get-DirTreeHash([string]$dir) {
  if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return $null }
  try { return (Get-TreeHash $dir) } catch { return $null }
}

function Get-GcEntries([string]$safeName) {
  # quarantined entries for a release name, sanitized the same way
  # Quarantine-Release sanitizes ('+' and friends -> '-').
  $gc = Join-Path $script:ReleasesDir '.gc'
  if (-not (Test-Path -LiteralPath $gc -PathType Container)) { return @() }
  $safe = $safeName -replace '[^A-Za-z0-9._-]', '-'
  return @(Get-ChildItem -LiteralPath $gc -Force |
    Where-Object { $_.Name -match ('^' + [regex]::Escape($safe) + '-\d{8}T\d{6}Z$') })
}

function Get-ProtectedPid {
  foreach ($n in @('lsass', 'csrss', 'wininit', 'services', 'svchost')) {
    $p = Get-Process -Name $n -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($p) { return $p.Id }
  }
  return $null
}

function Start-OsLock([string]$db) {
  # Holds an OS-level byte-range lock over sqlite's lock region -> any
  # lease.py _connect hits SQLITE_BUSY after busy_timeout (~10 s).
  $lockerPy = Join-Path $script:TmpDir 'oslock.py'
  @'
import sys, time, msvcrt
f = open(sys.argv[1], "r+b")
f.seek(0x3FFFFF00)
msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 8192)
time.sleep(120)
'@ | Set-Content -LiteralPath $lockerPy -Encoding UTF8
  return (Start-Process -FilePath $Python -ArgumentList ('"{0}" "{1}"' -f $lockerPy, $db) `
    -WorkingDirectory $script:TmpDir -PassThru -WindowStyle Hidden)
}

# --- legacy T-245 scenarios (kept for tests/test_t243_decision.py) --------------
function Test-Scenario([string]$name) {
  $root = Join-Path ([System.IO.Path]::GetTempPath()) ("gc245-" + [guid]::NewGuid().ToString('n').Substring(0, 12))
  $oldDb = $env:BH_LEASE_DB
  $oldPy = $script:PyExe
  $script:PyExe = $Python
  $detail = ''
  try {
    $pass = $false
    switch ($name) {
      'c1-collectable' {
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        New-LeaseDb $env:BH_LEASE_DB
        $l = New-GcLayout $root $script:RepoLease
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = $msgs -join ' | '
        $qentries = @(Get-GcEntries '0.5.0+aaaa0000')
        $pass = (-not (Test-Path -LiteralPath $l.cand)) -and ($qentries.Count -ge 1) -and
                (@($msgs | Where-Object { $_ -match "gc'd release" }).Count -ge 1)
      }
      'keep-live-pid' {
        # registry row for THIS pwsh pid (alive) pointing at the candidate
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        New-LeaseDb $env:BH_LEASE_DB
        $l = New-GcLayout $root $script:RepoLease
        Add-RegistryRow $env:BH_LEASE_DB $PID $l.cand 0
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand) -and
                (@($msgs | Where-Object { $_ -match 'in-use' }).Count -ge 1)
      }
      'b1-old-lease' {
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        New-LeaseDb $env:BH_LEASE_DB
        $stub = Join-Path $root 'old-lease.py'
        Write-OldLeasePy $stub
        $l = New-GcLayout $root $stub
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand) -and
                (@($msgs | Where-Object { $_ -match 'old lease\.py' }).Count -ge 1)
      }
      'a4-bad-python' {
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        New-LeaseDb $env:BH_LEASE_DB
        $l = New-GcLayout $root $script:RepoLease
        $script:PyExe = Join-Path $root 'no-such-python.exe'   # cannot run
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand) -and
                (@($msgs | Where-Object { $_ -match 'could not run' }).Count -ge 1)
      }
      'a5-stale-exit' {
        # stale $LASTEXITCODE=1 must drive NEITHER decision: an in-use dir is
        # still kept AND a collectable one still quarantined on the same run.
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        New-LeaseDb $env:BH_LEASE_DB
        $l = New-GcLayout $root $script:RepoLease          # l.cand = collectable
        $held = Join-Path $script:ReleasesDir '0.5.0+bbbb1111'  # in-use, older
        $null = New-Item -ItemType Directory -Path (Join-Path $held 'bhkit') -Force
        Copy-Item -LiteralPath $script:RepoLease -Destination (Join-Path $held 'bhkit\lease.py')
        (Get-Item -LiteralPath $held).CreationTime = (Get-Date).AddDays(-4)
        Add-RegistryRow $env:BH_LEASE_DB $PID $held 0
        cmd /c exit 1 | Out-Null                            # stale LASTEXITCODE=1
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $held) -and
                (-not (Test-Path -LiteralPath $l.cand)) -and
                (@($msgs | Where-Object { $_ -match 'in-use' }).Count -ge 1) -and
                (@($msgs | Where-Object { $_ -match "gc'd release" }).Count -ge 1)
      }
      'a1-corrupt-db' {
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        $null = New-Item -ItemType Directory -Path (Split-Path $env:BH_LEASE_DB -Parent) -Force
        [System.IO.File]::WriteAllText($env:BH_LEASE_DB, 'this is not a sqlite database')
        $l = New-GcLayout $root $script:RepoLease
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand) -and
                (@($msgs | Where-Object { $_ -match 'keep release' }).Count -ge 1)
      }
      'a2-db-is-dir' {
        $env:BH_LEASE_DB = Join-Path $root 'state-as-dir'
        $null = New-Item -ItemType Directory -Path $env:BH_LEASE_DB -Force
        $l = New-GcLayout $root $script:RepoLease
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand)
      }
      'a3-missing-db' {
        $env:BH_LEASE_DB = Join-Path $root 'no\such\lease.sqlite'  # never created
        $l = New-GcLayout $root $script:RepoLease
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand) -and
                (@($msgs | Where-Object { $_ -match 'registry-unreadable|keep release' }).Count -ge 1)
      }
      'keep-no-leasepy' {
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        New-LeaseDb $env:BH_LEASE_DB
        $l = New-GcLayout $root $null                       # no lease.py at all
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand) -and
                (@($msgs | Where-Object { $_ -match 'no lease\.py' }).Count -ge 1)
      }
      default {
        return @{ pass = $false; detail = "unknown scenario '$name'" }
      }
    }
    return @{ pass = $pass; detail = $detail }
  } catch {
    return @{ pass = $false; detail = "harness error: $($_.Exception.Message)" }
  } finally {
    $script:PyExe = $oldPy
    if ($null -ne $oldDb) { $env:BH_LEASE_DB = $oldDb }
    else { Remove-Item Env:BH_LEASE_DB -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
  }
}

# --- T-245b scenarios ----------------------------------------------------------
function Invoke-Case245b([string]$name) {
  $root = Join-Path ([System.IO.Path]::GetTempPath()) ("gc245b-" + [guid]::NewGuid().ToString('n').Substring(0, 12))
  $null = New-Item -ItemType Directory -Path $root -Force
  $oldDb = $env:BH_LEASE_DB
  $oldRun = $env:BH_RUN_ID
  $oldPy = $script:PyExe
  $script:PyExe = $Python
  $sent = $null
  $locker = $null
  $script:ReleasesDir = $null
  try {
    # shared prologue for the X+Y cases: healthy db, sentinel on X.
    function New-XyCase([switch]$MovableX, [string]$xLease = '', [string]$yLease = '') {
      $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
      New-LeaseDb $env:BH_LEASE_DB
      $xl = if ($xLease) { $xLease } else { $script:RepoLease }
      $yl = if ($yLease) { $yLease } else { $script:RepoLease }
      $l = New-GcLayoutXY $root $xl $yl
      $script:Sent = Start-Sentinel $root $env:BH_LEASE_DB $l.x -Movable:$MovableX
      if (-not (Wait-Sentinel $script:Sent)) {
        throw "sentinel never became ready (movable=$MovableX)"
      }
      return $l
    }
    function Finish-XyCase($l, [bool]$expectYQuarantined, [bool]$checkMsgs, $extra) {
      $hashX = Get-DirTreeHash $l.x
      $r = Invoke-Gc $l
      $msgs = $r.msgs
      $detail = ($msgs -join ' | ')
      if ($extra) { $detail = "$detail || $extra" }
      $xOk = ((Get-DirTreeHash $l.x) -eq $hashX) -and (Test-Path -LiteralPath $l.x -PathType Container)
      $yGone = -not (Test-Path -LiteralPath $l.y -PathType Container)
      $yQ = @(Get-GcEntries '0.4.0+yyyy2222').Count -ge 1
      $sum = Get-GcSummary $msgs
      # A3: the sentinel must still be alive and reporting OK (cwd valid,
      # held file readable) after GC -- proof X was not disturbed.
      $sentOk = $false
      if ($script:Sent -and -not $script:Sent.proc.HasExited -and
          (Test-Path -LiteralPath $script:Sent.status -PathType Leaf)) {
        $sentOk = ((Get-Content -LiteralPath $script:Sent.status -Raw) -match 'OK')
      }
      $pass = $xOk -and $sentOk -and ($yQ -eq $expectYQuarantined)
      if ($checkMsgs -and $expectYQuarantined) {
        $pass = $pass -and ($null -ne $sum) -and ($sum.q -ge 1)
      }
      return @{ pass = $pass; detail = "$detail || sentinel_ok=$sentOk"; msgs = $msgs; sum = $sum; secs = $r.secs }
    }

    switch ($name) {
      # ---- positive control: idle Y MUST be quarantined every run ----------
      'positive-y' {
        $l = New-XyCase
        $hashX = Get-DirTreeHash $l.x
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = "gc_secs=$([math]::Round($r.secs,2)) | " + ($msgs -join ' | ')
        $yQ = @(Get-GcEntries '0.4.0+yyyy2222')
        $sum = Get-GcSummary $msgs
        $pass = (-not (Test-Path -LiteralPath $l.y)) -and ($yQ.Count -ge 1) -and
                ((Get-DirTreeHash $l.x) -eq $hashX) -and
                ($null -ne $sum -and $sum.q -ge 1) -and ($r.secs -lt 30)
        return @{ pass = $pass; detail = $detail }
      }
      # ---- A4/A5: quarantine purge ----------------------------------------
      'purge' {
        $l = New-XyCase
        $gc = Join-Path $script:ReleasesDir '.gc'
        $null = New-Item -ItemType Directory -Path $gc -Force
        $old = [DateTime]::UtcNow.AddDays(-8)
        $new = [DateTime]::UtcNow.AddDays(-1)
        # valid name + old -> purged (dir and file)
        $pdir = Join-Path $gc '0.1.0-old1111-20200101T000000Z'
        $pfile = Join-Path $gc '0.3.0-file3333-20200101T000000Z'
        $null = New-Item -ItemType Directory -Path $pdir -Force
        [System.IO.File]::WriteAllText((Join-Path $pdir 'x.txt'), 'old')
        [System.IO.File]::WriteAllText($pfile, 'old')
        foreach ($e in @($pdir, $pfile)) {
          (Get-Item -LiteralPath $e).LastWriteTimeUtc = $old
        }
        # valid name + recent -> kept
        $keepNew = Join-Path $gc '0.2.0-new2222-20261117T000000Z'
        $null = New-Item -ItemType Directory -Path $keepNew -Force
        (Get-Item -LiteralPath $keepNew).LastWriteTimeUtc = $new
        # invalid name + old -> kept + warning
        $bad = Join-Path $gc 'not a quarantine entry!.txt'
        [System.IO.File]::WriteAllText($bad, 'x')
        (Get-Item -LiteralPath $bad).LastWriteTimeUtc = $old
        $hashX = Get-DirTreeHash $l.x
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = ($msgs -join ' | ')
        $sum = Get-GcSummary $msgs
        $pass = (-not (Test-Path -LiteralPath $pdir)) -and
                (-not (Test-Path -LiteralPath $pfile)) -and
                (Test-Path -LiteralPath $keepNew) -and
                (Test-Path -LiteralPath $bad) -and
                ((Get-DirTreeHash $l.x) -eq $hashX) -and
                ($null -ne $sum -and $sum.p -eq 2 -and $sum.q -ge 1)
        return @{ pass = $pass; detail = $detail }
      }
      # ---- DB layer --------------------------------------------------------
      'db-corrupt' {
        $l = New-XyCase -MovableX
        [System.IO.File]::WriteAllText($env:BH_LEASE_DB, 'this is not a sqlite database')
        $res = Finish-XyCase $l $false $false $null
        return @{ pass = $res.pass; detail = $res.detail }
      }
      'db-is-dir' {
        $l = New-XyCase -MovableX
        Remove-Item -LiteralPath $env:BH_LEASE_DB -Force
        $null = New-Item -ItemType Directory -Path $env:BH_LEASE_DB -Force
        $res = Finish-XyCase $l $false $false $null
        return @{ pass = $res.pass; detail = $res.detail }
      }
      'db-missing-ro' {
        $l = New-XyCase -MovableX
        $dbDir = Split-Path $env:BH_LEASE_DB -Parent
        Remove-Item -LiteralPath $env:BH_LEASE_DB -Force
        # read-only parent via icacls deny-write for the current user
        $me = "$env:USERDOMAIN\$env:USERNAME"
        $ro = $false
        try {
          & icacls $dbDir /deny "${me}:(OI)(CI)M" 2>$null | Out-Null
          $ro = ($LASTEXITCODE -eq 0)
        } catch { $ro = $false }
        $detailExtra = "ro_acl=$ro"
        $res = Finish-XyCase $l $false $false $detailExtra
        # restore ACL so temp cleanup works
        try { & icacls $dbDir /remove:d "${me}" /T 2>$null | Out-Null } catch {}
        return @{ pass = $res.pass; detail = $res.detail }
      }
      'db-busy' {
        $l = New-XyCase -MovableX
        $locker = Start-OsLock $env:BH_LEASE_DB
        try {
          $res = Finish-XyCase $l $false $false "busy_lock_pid=$($locker.Id)"
        } finally {
          try { if (-not $locker.HasExited) { $locker.Kill() } } catch {}
        }
        $locker = $null
        return @{ pass = $res.pass; detail = $res.detail }
      }
      # ---- environment layer ------------------------------------------------
      'env-pyexe-missing' {
        $l = New-XyCase -MovableX
        $script:PyExe = Join-Path $root 'no-such-python.exe'
        $res = Finish-XyCase $l $false $false $null
        return @{ pass = $res.pass; detail = $res.detail }
      }
      'env-pyexe-wrongver' {
        $l = New-XyCase -MovableX
        $fake = Join-Path $root 'fake-python.cmd'
        [System.IO.File]::WriteAllText($fake, "@echo off`r`necho Python 2.7.18`r`nexit /b 3`r`n")
        $script:PyExe = $fake
        $res = Finish-XyCase $l $false $false $null
        return @{ pass = $res.pass; detail = $res.detail }
      }
      'env-leasepy-importerr' {
        # X carries a lease.py that cannot even be imported -> interpreter
        # exits non-zero with no verdict -> keep. X is movable so a wrong
        # verdict would really move it; Y stays healthy and must quarantine.
        $broken = Join-Path $root 'broken-lease.py'
        Write-BrokenLeasePy $broken
        $l = New-XyCase -MovableX
        Copy-Item -LiteralPath $broken -Destination (Join-Path $l.x 'bhkit\lease.py') -Force
        $hashX = Get-DirTreeHash $l.x
        $r = Invoke-Gc $l
        $msgs = $r.msgs
        $detail = ($msgs -join ' | ')
        $xOk = ((Get-DirTreeHash $l.x) -eq $hashX) -and (Test-Path -LiteralPath $l.x)
        $yQ = @(Get-GcEntries '0.4.0+yyyy2222').Count -ge 1
        return @{ pass = ($xOk -and $yQ); detail = $detail }
      }
      'env-stale-exit' {
        $l = New-XyCase -MovableX
        cmd /c exit 1 | Out-Null
        $res = Finish-XyCase $l $true $true $null
        return @{ pass = $res.pass; detail = $res.detail }
      }
      # ---- ownership / liveness --------------------------------------------
      'own-runid-deadparent' {
        # A live lease whose owner_run_id embeds a dead same-host pid: the
        # lease itself is still valid (TTL-bound), and with no registry row
        # proving the owner is elsewhere it pins EVERY dir fail-closed --
        # so Y legitimately stays too; only X's safety is asserted.
        $l = New-XyCase -MovableX
        $deadRid = "$($env:COMPUTERNAME.ToLower()):2147483646:deadbeef"
        Add-LeaseRow $env:BH_LEASE_DB $deadRid 300 't'
        $res = Finish-XyCase $l $false $false "deadRid=$deadRid"
        return @{ pass = $res.pass; detail = $res.detail }
      }
      'own-runid-arbitrary' {
        # Same fail-closed shape: an owner_run_id that cannot be parsed to a
        # pid is unattributable -> lease-unattributed -> every dir keeps.
        $l = New-XyCase -MovableX
        Add-LeaseRow $env:BH_LEASE_DB 'not-a-run-id-at-all' 300 't'
        $res = Finish-XyCase $l $false $false $null
        return @{ pass = $res.pass; detail = $res.detail }
      }
      'own-sentinel-elevated' {
        $l = New-XyCase -MovableX
        $ppid = Get-ProtectedPid
        if ($ppid) { Add-RegistryRow $env:BH_LEASE_DB $ppid $l.x 0 }
        $res = Finish-XyCase $l $true $true "protected_pid=$ppid"
        return @{ pass = $res.pass; detail = $res.detail }
      }
      'own-clock-plus1h' {
        $l = New-XyCase -MovableX
        $spid = $script:Sent.proc.Id
        Set-RegistryHeartbeat $env:BH_LEASE_DB $spid ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() + 3600)
        $res = Finish-XyCase $l $true $true "sentinel_pid=$spid hb=+1h"
        return @{ pass = $res.pass; detail = $res.detail }
      }
      'quarantine-mtime' {
        # T-252 BUG3: Directory.Move PRESERVES LastWriteTimeUtc -- a release
        # already older than the 7d purge window landed in .gc instantly
        # purgable, bypassing the review window. Quarantine-Release must
        # restamp the destination's mtime to now (or report
        # 'timestamp-failed'); the purge must then leave it alone.
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        New-LeaseDb $env:BH_LEASE_DB
        $l = New-GcLayoutXY $root $null $null
        (Get-Item -LiteralPath $l.y -Force).LastWriteTimeUtc = [DateTime]::UtcNow.AddDays(-30)
        $q = Quarantine-Release $l.y
        $dst = $q.dest
        $fresh = $false
        if ($dst -and (Test-Path -LiteralPath $dst -PathType Container)) {
          $age = ([DateTime]::UtcNow - (Get-Item -LiteralPath $dst -Force).LastWriteTimeUtc).TotalSeconds
          $fresh = ($age -ge -60 -and $age -le 60)
        }
        $purged = Invoke-QuarantinePurge
        $survived = ($null -ne $dst) -and (Test-Path -LiteralPath $dst -PathType Container)
        $detail = "moved=$($q.moved) reason=$($q.reason) fresh=$fresh purged=$purged survived=$survived"
        $pass = ($q.moved -eq $true) -and ($q.reason -ne 'timestamp-failed') -and $fresh -and $survived
        return @{ pass = $pass; detail = $detail }
      }
      # ---- compatibility -----------------------------------------------------
      'compat-leasepy-050' {
        if (-not $script:LeaseOld219) { return @{ pass = $false; detail = 'lease-45ec2da.py unavailable (git show failed)' } }
        $l = New-XyCase -MovableX -xLease $script:LeaseOld219
        $res = Finish-XyCase $l $true $true $null
        $hasOldMsg = @($res.msgs | Where-Object { $_ -match 'old lease\.py' }).Count -ge 1
        return @{ pass = ($res.pass -and $hasOldMsg); detail = $res.detail }
      }
      default {
        return @{ pass = $false; detail = "unknown case '$name'" }
      }
    }
  } catch {
    return @{ pass = $false; detail = "harness error: $($_.Exception.Message)" }
  } finally {
    Stop-Sentinel $script:Sent
    if ($locker) { try { if (-not $locker.HasExited) { $locker.Kill() } } catch {} }
    $script:PyExe = $oldPy
    if ($null -ne $oldDb) { $env:BH_LEASE_DB = $oldDb } else { Remove-Item Env:BH_LEASE_DB -ErrorAction SilentlyContinue }
    if ($null -ne $oldRun) { $env:BH_RUN_ID = $oldRun } else { Remove-Item Env:BH_RUN_ID -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
    $script:Sent = $null
  }
}

# race: sentinel alive + corrupt DB, N GC rounds -> X must never move
function Invoke-Race([int]$rounds) {
  $root = Join-Path ([System.IO.Path]::GetTempPath()) ("gc245b-race-" + [guid]::NewGuid().ToString('n').Substring(0, 10))
  $null = New-Item -ItemType Directory -Path $root -Force
  $oldDb = $env:BH_LEASE_DB
  try {
    $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
    New-LeaseDb $env:BH_LEASE_DB
    $l = New-GcLayoutXY $root $script:RepoLease $script:RepoLease
    $script:Sent = Start-Sentinel $root $env:BH_LEASE_DB $l.x
    if (-not (Wait-Sentinel $script:Sent)) { return @{ pass = $false; detail = 'sentinel never ready' } }
    [System.IO.File]::WriteAllText($env:BH_LEASE_DB, 'this is not a sqlite database')
    $hashX = Get-DirTreeHash $l.x
    $moved = 0
    $keptLines = 0
    for ($i = 0; $i -lt $rounds; $i++) {
      if (-not (Test-Path -LiteralPath $l.x -PathType Container)) { $moved++; continue }
      $r = Invoke-Gc $l
      if (@($r.msgs | Where-Object { $_ -match 'quarantined=\d+ purged=\d+ kept=\d+' }).Count -ge 1) { $keptLines++ }
      if (-not (Test-Path -LiteralPath $l.x -PathType Container)) { $moved++ }
    }
    $hashAfter = Get-DirTreeHash $l.x
    $sentOk = (-not $script:Sent.proc.HasExited) -and
              ((Get-Content -LiteralPath $script:Sent.status -Raw) -match 'OK')
    $detail = "rounds=$rounds moved=$moved hash_same=$($hashAfter -eq $hashX) sentinel_ok=$sentOk summary_lines=$keptLines"
    return @{ pass = ($moved -eq 0 -and $hashAfter -eq $hashX -and $sentOk); detail = $detail }
  } catch {
    return @{ pass = $false; detail = "race harness error: $($_.Exception.Message)" }
  } finally {
    Stop-Sentinel $script:Sent
    if ($null -ne $oldDb) { $env:BH_LEASE_DB = $oldDb } else { Remove-Item Env:BH_LEASE_DB -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
    $script:Sent = $null
  }
}

# sensitivity: mutant lease.py (fail-open registry) must turn >=3 DB cases red
function Invoke-Sensitivity {
  if (-not $script:LeaseMutantPath) { return @{ pass = $false; detail = 'mutant lease.py could not be built' } }
  $dbCases = @('corrupt', 'is-dir', 'missing-ro', 'busy')
  $red = 0
  $notes = @()
  foreach ($c in $dbCases) {
    $root = Join-Path ([System.IO.Path]::GetTempPath()) ("gc245b-sens-" + [guid]::NewGuid().ToString('n').Substring(0, 10))
    $null = New-Item -ItemType Directory -Path $root -Force
    $oldDb = $env:BH_LEASE_DB
    $script:Sent = $null
    $locker = $null
    try {
      $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
      New-LeaseDb $env:BH_LEASE_DB
      # X carries the MUTANT lease.py and is movable (no cwd/open handles in X)
      # so a wrong collectable verdict really does move it.
      $l = New-GcLayoutXY $root $script:LeaseMutantPath $script:RepoLease
      $script:Sent = Start-Sentinel $root $env:BH_LEASE_DB $l.x -Movable
      if (-not (Wait-Sentinel $script:Sent)) { $notes += "$c`:sentinel-not-ready"; continue }
      switch ($c) {
        'corrupt'    { [System.IO.File]::WriteAllText($env:BH_LEASE_DB, 'not sqlite') }
        'is-dir'     { Remove-Item -LiteralPath $env:BH_LEASE_DB -Force; $null = New-Item -ItemType Directory -Path $env:BH_LEASE_DB -Force }
        'missing-ro' { Remove-Item -LiteralPath $env:BH_LEASE_DB -Force }
        'busy'       { $locker = Start-OsLock $env:BH_LEASE_DB }
      }
      $null = Invoke-Gc $l
      $xMoved = -not (Test-Path -LiteralPath $l.x -PathType Container)
      if ($xMoved) { $red++ }
      $notes += "$c`:$(@('kept','MOVED')[$xMoved])"
    } catch {
      $notes += "$c`:err=$($_.Exception.Message)"
    } finally {
      Stop-Sentinel $script:Sent
      if ($locker) { try { if (-not $locker.HasExited) { $locker.Kill() } } catch {} }
      if ($null -ne $oldDb) { $env:BH_LEASE_DB = $oldDb } else { Remove-Item Env:BH_LEASE_DB -ErrorAction SilentlyContinue }
      Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
      $script:Sent = $null
    }
  }
  $detail = "red_cases=$red/4 ($($notes -join ', ')) -- need >=3 for the harness to measure anything"
  return @{ pass = ($red -ge 3); detail = $detail }
}

# 2x2: installer(old/new) x lease.py(old/new); in-use X must never move/delete
function Invoke-Matrix22 {
  if (-not $script:InstallerOldSrc -or -not $script:LeaseOld244) {
    return @{ pass = $false; detail = 'old installer or old lease.py unavailable (git show failed)' }
  }
  $cells = @(
    @{ inst = 'old'; isrc = $script:InstallerOldSrc; lease = 'old'; lpath = $script:LeaseOld244; tag = 'old-installer+old-lease' },
    @{ inst = 'old'; isrc = $script:InstallerOldSrc; lease = 'new'; lpath = $script:RepoLease;     tag = 'old-installer+new-lease' },
    @{ inst = 'new'; isrc = $script:InstallerSrc;  lease = 'old'; lpath = $script:LeaseOld244; tag = 'new-installer+old-lease' },
    @{ inst = 'new'; isrc = $script:InstallerSrc;  lease = 'new'; lpath = $script:RepoLease;     tag = 'new-installer+new-lease' }
  )
  $notes = @()
  $bad = 0
  foreach ($cell in $cells) {
    $root = Join-Path ([System.IO.Path]::GetTempPath()) ("gc245b-22-" + [guid]::NewGuid().ToString('n').Substring(0, 10))
    $null = New-Item -ItemType Directory -Path $root -Force
    $oldDb = $env:BH_LEASE_DB
    $script:Sent = $null
    try {
      # import THIS cell's installer functions (overwrites prior imports)
      Import-InstallerFunctions $cell.isrc @('Read-Pins', 'Remove-Staging',
        'Remove-Release', 'Read-VerdictLine', 'Test-CollectableVerdict',
        'Quarantine-Release', 'Invoke-QuarantinePurge', 'Invoke-ReleaseGC') -Optional
      $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
      New-LeaseDb $env:BH_LEASE_DB
      $l = New-GcLayoutXY $root $cell.lpath $script:RepoLease
      $script:Sent = Start-Sentinel $root $env:BH_LEASE_DB $l.x -Movable
      if (-not (Wait-Sentinel $script:Sent)) { $notes += "$($cell.tag):sentinel-not-ready"; $bad++; continue }
      $hashX = Get-DirTreeHash $l.x
      $null = Invoke-Gc $l
      $xGone = -not (Test-Path -LiteralPath $l.x -PathType Container)
      $hashSame = ((Get-DirTreeHash $l.x) -eq $hashX)
      $yState = if (Test-Path -LiteralPath $l.y) { 'kept' } elseif (@(Get-GcEntries '0.4.0+yyyy2222').Count -ge 1) { 'quarantined' } else { 'deleted' }
      $cellOk = (-not $xGone) -and $hashSame
      if (-not $cellOk) { $bad++ }
      $notes += "$($cell.tag):x=$(if($cellOk){'safe'}else{'LOST'}) y=$yState"
    } catch {
      $notes += "$($cell.tag):err=$($_.Exception.Message)"; $bad++
    } finally {
      Stop-Sentinel $script:Sent
      if ($null -ne $oldDb) { $env:BH_LEASE_DB = $oldDb } else { Remove-Item Env:BH_LEASE_DB -ErrorAction SilentlyContinue }
      Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
      $script:Sent = $null
    }
  }
  # restore the NEW installer functions for any later scenario
  Import-InstallerFunctions $script:InstallerSrc $script:FnNames -Optional
  $detail = ($notes -join ' | ')
  return @{ pass = ($bad -eq 0); detail = $detail }
}

# --- runner --------------------------------------------------------------------
$legacy = @('a1-corrupt-db', 'a2-db-is-dir', 'a3-missing-db', 'a4-bad-python',
            'a5-stale-exit', 'b1-old-lease', 'c1-collectable', 'keep-live-pid',
            'keep-no-leasepy')
$xyCases = @('db-corrupt', 'db-is-dir', 'db-missing-ro', 'db-busy',
             'env-pyexe-missing', 'env-pyexe-wrongver', 'env-leasepy-importerr',
             'env-stale-exit', 'own-runid-deadparent', 'own-runid-arbitrary',
             'own-sentinel-elevated', 'own-clock-plus1h', 'compat-leasepy-050',
             'quarantine-mtime')
$special = @()
if (-not $NoPositive)   { $special += 'positive-y' }
if (-not $NoPurge)      { $special += 'purge' }
if (-not $NoRace)       { $special += 'race-300' }
if (-not $NoSensitivity){ $special += 'sensitivity' }
if (-not $NoMatrix22)   { $special += 'matrix-22' }
$all = @($legacy) + @($xyCases) + @($special)
$names = if ($Scenario -eq 'all') { $all } else { @($Scenario) }
$fail = 0
foreach ($n in $names) {
  if ($legacy -contains $n) {
    $r = Test-Scenario $n
  } elseif ($xyCases -contains $n -or $n -eq 'positive-y' -or $n -eq 'purge') {
    $r = Invoke-Case245b $n
  } elseif ($n -eq 'race-300') {
    $r = Invoke-Race $RaceRounds
  } elseif ($n -eq 'sensitivity') {
    $r = Invoke-Sensitivity
  } elseif ($n -eq 'matrix-22') {
    $r = Invoke-Matrix22
  } else {
    $r = @{ pass = $false; detail = "unknown scenario '$n'" }
  }
  if ($r.pass) {
    Write-Host "SCENARIO ${n}: PASS -- $($r.detail)"
  } else {
    Write-Host "SCENARIO ${n}: FAIL -- $($r.detail)"
    $fail++
  }
}
Remove-Item -LiteralPath $script:TmpDir -Recurse -Force -ErrorAction SilentlyContinue
if ($fail -eq 0) { exit 0 } else { exit 1 }
