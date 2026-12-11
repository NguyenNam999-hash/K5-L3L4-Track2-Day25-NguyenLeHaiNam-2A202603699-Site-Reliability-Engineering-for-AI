# Agent notes: Track 2 Day 25 lab (student repo)

Graded individual lab: keep an AI gateway inside SLO (TTFT p95 ≤ 800 ms, 99% availability / 30 days) against a mock
streaming provider. Mock provider and gateway both run locally on the Python standard library; scenario entrypoint is
`lab.py`, the only file a learner edits for behaviour is `submission/policy.py` (plus `slo.json`, `alerts.json`,
`REPORT.md`). Docs and user-facing output are Vietnamese. Spec: `docs/GUIDE.md`; checkpoints: `CHECKPOINTS.md`.

## Commands

- `make check`, `make baseline|chaos|fairness|ramp|burn|all|serve|submit-check|test`. Makefile picks `.venv/bin/python`
  when it exists, else `python3` — so `make <target>` and `python3 lab.py <target>` are equivalent, and a stale `.venv`
  will shadow the system interpreter.
- No `make` (Windows): `py check_setup.py`, `py lab.py all`, `py -m labkit`; set `PYTHONUTF8=1` for Vietnamese output.
- Single test: `python3 -m pytest -q tests/test_smoke.py::test_bad_key_is_401`.
- CI (`.github/workflows/ci.yml`, Python 3.11 + 3.13) runs only `check_setup.py`, `sha256sum -c FROZEN.sha256`, `pytest tests`.
- macOS has no `sha256sum`: use `shasum -a 256 -c FROZEN.sha256`.
- Timings: `ramp` ~50 s, `all` ~2 min. `ramp` is timing-sensitive — do not run it alongside other heavy jobs, and note
  that numbers vary slightly between runs (SEED=25 fixes the load plan, not the wall clock).

## Editable vs frozen

- Editable: `submission/policy.py`, `submission/slo.json`, `submission/alerts.json`, `submission/REPORT.md`.
- Frozen and hash-locked by `FROZEN.sha256`: `lab.py`, `vlab/`, `labkit/`, `check_setup.py`, `Makefile`. Restore with
  `git checkout -- <path>`. `labkit` also rejects extra `.py` files in `vlab/`, `labkit/`, or `provider.py`/`gateway.py`/
  `policy.py` at repo root.
- `results/` is written only by `lab.py`; never hand-edit it. Use `python3 lab.py ramp --out results/before` for
  before/after snapshots (the `--out` directory is allowed and expected for REPORT numbers).
- `demos/` holds lecture anti-patterns, including deliberate fake hardcoded keys; `labkit` skips it in the secret scan.
  Not part of the submission.
- `assignments/otel-jaeger/` is a separate Docker assignment with its own `check_assignment.py`; `lab.py` and `labkit`
  do not cover it.

## Results are bound to file hashes

- Every `lab.py` run stamps `meta.policy_sha256`; `burn` also stamps `meta.alerts_sha256`. `python3 -m labkit` fails when
  `results/` was produced by a different `policy.py` or `alerts.json`.
- Therefore: after any `policy.py` edit rerun `make all`; after any `alerts.json` edit rerun `make burn`. Editing results
  by hand or copying stale JSON breaks the check.
- Required outputs: `baseline.json`, `chaos.json`, `fairness.json`, `ramp.csv`, `ramp_meta.json`, `alerts.json`, plus
  `*.requests.jsonl` / `*.spans.jsonl` logs (`spans` capped at 200 records).
- Submission gate is `python3 -m labkit` printing `Sẵn sàng nộp.` (`✗` = blocking error, `!` = warning). It checks form
  only, not correctness.

## Harness quirks

- `policy.py` must stay stdlib-only, must not import from `vlab/`, and must keep these hook names: `CONFIG`,
  `backoff_delay`, `is_retryable`, `CircuitBreaker`, `TokenBucket`, `should_shed`.
- Each scenario boots its own provider + gateway on ephemeral localhost ports; `make serve` uses fixed `:9100` (provider)
  and `:8025` (gateway) for manual `curl`. Localhost bind must work.
- Tenant keys: `key-shop`, `key-bank`, `key-batch`, `key-noisy` map to tenants `shop`, `bank`, `batch`, `noisy`.
- Provider capacity: `main-large` 6 decode slots, `fallback-small` 12; per-key ITPM limits return `429` + `retry-after`.
- `results/` is created on the first run and is not gitignored; committing it is expected for submission. `.venv/`,
  caches and `.env` are ignored.

## Working with the learner

- Explain concepts (SLI/SLO/SLA, error budget, TTFT vs TPOT, open vs closed loop, Little's law, goodput, retry storms,
  full jitter, circuit breaker states, token buckets, admission control, burn rate, multiwindow alerts, runbooks,
  blameless postmortems, OTel GenAI semconv pinned at v0.1.0). Do not write `policy.py`, `alerts.json` or `REPORT.md`
  for them, and do not hand them tuned `CONFIG` values or alert thresholds.
- Never implement a policy that detects the running scenario (argv, env, harness clock, stack frames, `results/` files)
  instead of reacting to gateway signals — `RULES.md` caps that at 40 points.
- Every number in `REPORT.md` must exist in `results/`; do not invent or extrapolate measurements.
- Never place real keys, tokens or customer data in files, prompts or examples.
