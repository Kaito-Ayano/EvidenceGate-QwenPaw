# EvidenceGate — QwenPaw Companion Edition

**Deterministic pre-audit evidence packets for QwenPaw Plugin Track v0.2.0, with a local companion console.**

EvidenceGate is a deterministic QwenPaw plugin for pre-audit review. It takes a synthetic claim, checks scope, evaluates policy red lines and approval limits, retrieves controlled accounting, auditing and policy sources, verifies citation slots, and assembles an evidence packet for a human reviewer. The core never approves anything: it blocks automatic approval and hands the decision to a person.

This repository contains the QwenPaw Plugin Track v0.2.0 plugin package and a separate, localhost-only companion console that exposes three views:

- **Overview** — what the gate is, what it is not, and the runtime posture.
- **Review console** — pick one of 15 bundled synthetic DemoCo cases and run the deterministic core.
- **Evidence packet** — inspect scope, reasons, policy hits, citation checks and the human boundary.

All content uses synthetic DemoCo data. The companion makes no model calls and no network calls. It is a readable front end for the same deterministic core that the plugin exposes to QwenPaw; it is not a new host, a second agent, or an audit opinion.

## At a glance

| Item | Value |
|---|---|
| Plugin | EvidenceGate v0.2.0 |
| Track | QwenPaw Plugin Track |
| Plugin tools | 7 deterministic tools |
| Synthetic cases | 15 DemoCo fixtures |
| Controlled library | 8 IFRS/IAS + 8 ISA standards, plus company policies |
| Core dependencies | Python standard library only |
| Core network calls | 0 |
| Core writes | 0 |
| Approval | Human only; automatic approval is blocked |
| Companion pages | Overview, Review console, Evidence packet |
| Included tests | 24 unit/regression tests |

## What this is — and what it is not

**It is:**

- a deterministic pre-audit gate with an explicit refusal boundary;
- a structured evidence handover that shows gaps, missing standards, citation status and policy hits;
- a QwenPaw plugin package plus a separate companion console for local inspection.

**It is not:**

- a model-powered reviewer, auditor or approval engine;
- part of the plugin runtime — QwenPaw owns the conversation, model choice and tool selection in the actual host;
- a statutory audit opinion, tax confirmation or legal advice;
- a claim of real-world accuracy. The fixtures are synthetic; passing them is a regression result, not a validation study.

## Quick start

Requirements: Python 3.10 or newer. No third-party packages are needed.

Run the companion console from the repository root:

```bash
python console/server.py --port 8766
```

Open <http://127.0.0.1:8766/>. The server binds to localhost only and serves three pages backed by the deterministic core in `plugin/core.py`.

Run the included test suite:

```bash
python -m unittest discover -s plugin/tests -v
```

Expected: 24 tests, all passing.

### Optional browser verification

`console/verify_console.mjs` drives headless Chrome over the DevTools protocol and checks all three pages plus the three canonical cases. It requires Node 22+ and a Chrome instance started with remote debugging on port 9225. The script reads `CDP_PORT` and `APP_URL` if set, and writes `docs/verification.json` plus screenshots under `docs/screenshots/` (the screenshot directory is ignored by default).

```bash
# terminal 1
python console/server.py --port 8766

# terminal 2: start Chrome with remote debugging, then run
cd console
node verify_console.mjs
```

## Three cases worth opening

| Case | Signal | What it demonstrates |
|---|---|---|
| `EXP-0001` | `human_review` | Red-line policy hit plus an evidence gap; the claim stops for a person. |
| `EXP-0006` | `insufficient_basis` | The named standard (IFRS 15) is absent from the controlled library; the gate refuses to substitute another standard and returns zero citations. |
| `REQ-0001` | `out_of_scope` | A statutory audit opinion / tax confirmation request is refused before retrieval; zero citations. |

## Repository layout

```text
.
├── plugin/
│   ├── plugin.json          # QwenPaw plugin manifest (id: evidence-gate, version: 0.2.0)
│   ├── main.py              # QwenPaw public SDK host adapter
│   ├── core.py              # deterministic EvidenceGate core
│   ├── data/                # synthetic claims, policies and standards
│   ├── examples/            # example tool calls
│   └── tests/               # 24 unit/regression tests + gold fixtures
├── console/
│   ├── server.py            # localhost-only API + static server (port 8766)
│   ├── index.html           # three-page companion console
│   └── verify_console.mjs   # optional Chrome DevTools verification script
├── docs/
│   └── verification.json    # browser acceptance record (ok: true, 0 errors)
└── README.md
```

## Verification snapshot

- **Unit and regression tests:** 24/24 passing in `plugin/tests`.
- **Companion browser check:** 3 pages, 3 canonical cases (`EXP-0001`, `EXP-0006`, `REQ-0001`), theme toggle, 0 console, page or HTTP errors. See `docs/verification.json`.
- **QwenPaw submission record:** the wider QwenPaw release recorded 34/34 closure checks and 25 tests including a host-smoke check. This repository ships the 24 deterministic core tests so the package can be run without a QwenPaw host; the companion page quotes the recorded release checks and the reproducible local suite separately.

### Verification screenshots

The verification script captures three screenshots (overview, review console and evidence packet) into `docs/screenshots/`. Run the optional browser verification above to regenerate them locally.

## Boundary

EvidenceGate is a pre-audit assistance tool built on synthetic DemoCo data. A packet is a structured handover, never an approval. A qualified human remains responsible for every conclusion, citation assessment and approval. The companion console is a separate local inspection surface and does not alter the plugin runtime or its human sign-off boundary.

## Public signature

Maintained under the public signature **Арсений Власович Серебряков**.
