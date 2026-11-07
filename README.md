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

## Docs

- Usage, install, bootstrap, run, API, trace, troubleshooting: `docs/KIT.md`
- Frozen contracts (harness convention §1, bhkit API §2, bootstrap §4):
  `.orchestrator/INTERFACES.md`
- Cross-repo map (what the orchestrator owns vs this kit) + skill routing:
  `E:\hermes-orchestrator\.orchestrator\STACK.md`
