# hermes-browser-kit

hermes-browser-kit provides `bhkit`, a pure-CDP helper library over
browser-harness for Hermes browser control: small verified primitives
(wait/find/click/type/state), M1 ops (upload/download/popups/frames/shadow
DOM/canvas/network), a JSONL action trace, and a workspace bootstrap
so agent snippets can `import bhkit` without ever breaking a run.

## Quickstart

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/install-bhkit.ps1 -WorkDir "$PWD\.bh-workspace"
scripts/bhkit-run.sh snippets/hello.py bhkit
```

That is: (1) install `bhkit` to `%LOCALAPPDATA%\hermes\lib\bhkit`,
(2) write `.bh-workspace\agent_helpers.py` from the template,
(3) execute the snippet against the shared debug Chrome on
`127.0.0.1:9222`, (4) inspect `$BH_AGENT_WORKSPACE/bhkit-actions.jsonl`
for the trace. Five commands at most, no admin, no new pip packages.

## Install & rollback

`scripts/install-bhkit.ps1` deploys `bhkit` as pinned, hash-verified
releases under `%LOCALAPPDATA%\hermes\lib\bhkit-releases\` with a shim +
`current.json` pointer. Modes: `Build` (default), `MigrateLegacy`,
`Rollback`, `RehearseRollback`.

```powershell
powershell -NoProfile -File scripts/install-bhkit.ps1 -Mode Rollback `
  -ReleaseId "0.6.0rc1+<h8>" -TargetDir "$env:LOCALAPPDATA\hermes\lib\bhkit"
```

**What rollback guarantees:** a code flip to a *pinned, hash-verified*
release — the on-disk tree hash must match the pin, and the release is
probed after the flip. It does **not** guarantee API-surface compatibility:

- A target missing required modules is reported
  `probe[active]: DEGRADED — missing: <names>` and the rollback is refused
  before the flip; `-AllowModuleLoss` accepts the degraded release for
  emergencies (verdict still printed, exit 0).
- A target whose `lease.py` declares an older `SCHEMA_VERSION` than the
  live lease DB's `PRAGMA user_version` is refused; `-AllowSchemaDowngrade`
  overrides with a warning naming both versions.
- `-Mode RehearseRollback -ReleaseId <id>` runs the full rollback on a
  temp copy of `TargetDir`/`ReleasesDir`/pins (plus a copy of the lease
  DB), verifies imports + offline selftest, prints the verdict, then
  deletes the copy — the live install is hash-checked byte-identical
  before and after.

## Docs

- Usage, install, bootstrap, run, API, trace, troubleshooting: `docs/KIT.md`
- Frozen contracts (harness convention §1, bhkit API §2, bootstrap §4):
  `.orchestrator/INTERFACES.md`
- Cross-repo map (what the orchestrator owns vs this kit) + skill routing:
  `E:\hermes-orchestrator\.orchestrator\STACK.md`
