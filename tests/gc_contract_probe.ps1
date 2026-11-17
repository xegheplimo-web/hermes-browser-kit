# tests/gc_contract_probe.ps1 -- T-245 oracle harness for the installer GC.
#
# Extracts the REAL Invoke-ReleaseGC + verdict helpers from
# scripts/install-bhkit.ps1 (sliced out of the script text, then
# Invoke-Expression'd -- the same code the installer runs, not a copy) and
# drives it against a synthetic release layout under %TEMP%. No mocks inside
# the GC decision; the only fakes are the filesystem layout, a pre-T-245
# lease.py stub, and a deliberately broken python path.
#
#   powershell -NoProfile -File tests/gc_contract_probe.ps1
#       [-Scenario <name>] [-Python <exe>] [-Installer <path>]
#
# Each scenario prints "SCENARIO <name>: PASS -- <detail>" or FAIL; exit 0
# only when every selected scenario passes.

param(
  [string]$Scenario = 'all',
  [string]$Python = '',
  [string]$Installer = ''
)
$ErrorActionPreference = 'Stop'

$script:RepoRoot = Split-Path $PSScriptRoot
if (-not $Installer) { $Installer = Join-Path $script:RepoRoot 'scripts\install-bhkit.ps1' }
$script:RepoLease = Join-Path $script:RepoRoot 'kit\bhkit\lease.py'
if (-not $Python) {
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd) { $Python = $cmd.Source }
}
if (-not $Python) { Write-Host 'HARNESS FAIL: no python found'; exit 2 }
if (-not (Test-Path -LiteralPath $script:RepoLease -PathType Leaf)) {
  Write-Host "HARNESS FAIL: repo lease.py missing at $script:RepoLease"; exit 2
}

# --- load the real functions from the installer --------------------------------
$src = Get-Content -LiteralPath $Installer -Raw
foreach ($fn in @('Read-Pins', 'Remove-Staging', 'Remove-Release',
                 'Read-VerdictLine', 'Test-CollectableVerdict', 'Invoke-ReleaseGC')) {
  $m = [regex]::Match($src, "(?ms)^function\s+$fn\b.*?^}")
  if (-not $m.Success) { Write-Host "HARNESS FAIL: cannot extract $fn from $Installer"; exit 2 }
  Invoke-Expression $m.Value
}

$script:PyExe = $Python

# --- helpers -------------------------------------------------------------------
function New-GcLayout([string]$root, [string]$leaseSrc) {
  # releases dir: candidate (oldest) + active + prev; keep floor = 2 so the
  # candidate is the only dir GC may weigh. Returns the paths.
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

function Invoke-Gc($layout) {
  # run the real GC; capture the keep/gc'd log lines (Write-Host -> stream 6)
  $msgs = @(Invoke-ReleaseGC ([System.IO.Path]::GetFullPath($layout.act)) `
            ([System.IO.Path]::GetFullPath($layout.prv)) 6>&1 |
            ForEach-Object { "$_" })
  return $msgs
}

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
        $msgs = Invoke-Gc $l
        $detail = $msgs -join ' | '
        $pass = (-not (Test-Path -LiteralPath $l.cand)) -and
                (@($msgs | Where-Object { $_ -match "gc'd release" }).Count -ge 1)
      }
      'keep-live-pid' {
        # registry row for THIS pwsh pid (alive) pointing at the candidate
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        New-LeaseDb $env:BH_LEASE_DB
        $l = New-GcLayout $root $script:RepoLease
        Add-RegistryRow $env:BH_LEASE_DB $PID $l.cand 0
        $msgs = Invoke-Gc $l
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
        $msgs = Invoke-Gc $l
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand) -and
                (@($msgs | Where-Object { $_ -match 'old lease\.py' }).Count -ge 1)
      }
      'a4-bad-python' {
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        New-LeaseDb $env:BH_LEASE_DB
        $l = New-GcLayout $root $script:RepoLease
        $script:PyExe = Join-Path $root 'no-such-python.exe'   # cannot run
        $msgs = Invoke-Gc $l
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand) -and
                (@($msgs | Where-Object { $_ -match 'could not run' }).Count -ge 1)
      }
      'a5-stale-exit' {
        # stale $LASTEXITCODE=1 must drive NEITHER decision: an in-use dir is
        # still kept AND a collectable one still deleted on the same run.
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        New-LeaseDb $env:BH_LEASE_DB
        $l = New-GcLayout $root $script:RepoLease          # l.cand = collectable
        $held = Join-Path $script:ReleasesDir '0.5.0+bbbb1111'  # in-use, older
        $null = New-Item -ItemType Directory -Path (Join-Path $held 'bhkit') -Force
        Copy-Item -LiteralPath $script:RepoLease -Destination (Join-Path $held 'bhkit\lease.py')
        (Get-Item -LiteralPath $held).CreationTime = (Get-Date).AddDays(-4)
        Add-RegistryRow $env:BH_LEASE_DB $PID $held 0
        cmd /c exit 1 | Out-Null                            # stale LASTEXITCODE=1
        $msgs = Invoke-Gc $l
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
        $msgs = Invoke-Gc $l
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand) -and
                (@($msgs | Where-Object { $_ -match 'keep release' }).Count -ge 1)
      }
      'a2-db-is-dir' {
        $env:BH_LEASE_DB = Join-Path $root 'state-as-dir'
        $null = New-Item -ItemType Directory -Path $env:BH_LEASE_DB -Force
        $l = New-GcLayout $root $script:RepoLease
        $msgs = Invoke-Gc $l
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand)
      }
      'a3-missing-db' {
        $env:BH_LEASE_DB = Join-Path $root 'no\such\lease.sqlite'  # never created
        $l = New-GcLayout $root $script:RepoLease
        $msgs = Invoke-Gc $l
        $detail = $msgs -join ' | '
        $pass = (Test-Path -LiteralPath $l.cand) -and
                (@($msgs | Where-Object { $_ -match 'registry-unreadable|keep release' }).Count -ge 1)
      }
      'keep-no-leasepy' {
        $env:BH_LEASE_DB = Join-Path $root 'state\lease.sqlite'
        New-LeaseDb $env:BH_LEASE_DB
        $l = New-GcLayout $root $null                       # no lease.py at all
        $msgs = Invoke-Gc $l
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

$all = @('a1-corrupt-db', 'a2-db-is-dir', 'a3-missing-db', 'a4-bad-python',
         'a5-stale-exit', 'b1-old-lease', 'c1-collectable', 'keep-live-pid',
         'keep-no-leasepy')
$names = if ($Scenario -eq 'all') { $all } else { @($Scenario) }
$fail = 0
foreach ($n in $names) {
  $r = Test-Scenario $n
  if ($r.pass) {
    Write-Host "SCENARIO ${n}: PASS -- $($r.detail)"
  } else {
    Write-Host "SCENARIO ${n}: FAIL -- $($r.detail)"
    $fail++
  }
}
if ($fail -eq 0) { exit 0 } else { exit 1 }
