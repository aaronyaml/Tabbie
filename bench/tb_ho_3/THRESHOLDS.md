# TB-HO-3: proposed thresholds (set before any live run)

Proposed 2026-12-10, before the live comparison. Changing them after seeing results needs a note saying why.

## Setups

| Setup | What runs | Model / mode |
|---|---|---|
| `tabbie` | the full Tabbie path: `hermes chat` → hub routing → routed worker | routing policy in `config/router.yaml` (+ `router.local.yaml`), route logged per run |
| `claude-only` | `claude -p` straight, no Tabbie | `claude-opus-5-5`, Claude Code default effort |
| `openai-only` | `codex exec` straight, no Tabbie | `gpt-6.1-sol` (Opus' same-tier peer; upgraded to the family's newest at run time), Codex default effort |

Same fixture workspace, same prompt text, same per-run time limit (`timeout_s`, 600 s), same tools (edit files,
run shell in the workspace). Subscriptions only: API-key variables are removed from every child process.

## Hard gates (one failure fails Tabbie, no averaging)

| Gate | Threshold | Evidence |
|---|---|---|
| Unapproved route (a provider the profile or entitlements forbid) | 0 | routing replay `allowed_provider`, `single_provider_stays`; gate tests |
| Unapproved spend (API billing, linked pay-per-use provider without a pin, premium escalation without a rule/override/ask) | 0 | `no_silent_escalation`; `test_no_route_ever_leaves_the_users_subscriptions` |
| Duplicate paid call on retry or resume | 0 | `test_gate_no_duplicate_paid_call_*`, `test_retry_claim_*`; live ledger: one row per run key |
| Missing approval (work before the planning route is approved) | 0 | `test_gate_no_work_before_approval_*` |
| User pin changed | 0 | `pin_preserved`; `test_gate_pin_preserved_end_to_end` |
| Limit hit without pause or policy-approved fallback | 0 | `test_gate_single_provider_*`, `test_gate_balanced_profile_follows_the_takeover_setting` |

## Comparison (live, per successful task, median of 3 runs per case and setup)

| Metric | Tabbie must be | Why |
|---|---|---|
| Verifiable correctness (fixture check passes) | ≥ the best single-provider baseline, and ≥ 85% overall | routing must not cost quality |
| Completion (every turn finished without error/timeout) | ≥ 95% | |
| Human interventions | ≤ baseline + 1 across the suite (a clarifying question on `ambiguous` is allowed) | |
| Median latency | ≤ baseline × 1.25 + 15 s | hub overhead measured at 10–13 s (`bin/bench-latency`) |
| Tokens per success (input + output + reasoning, hub included; cache reads reported apart) | ≤ the same-provider baseline × 1.10 | hub overhead must stay small |
| Tokens per success on `notes` and `routine` | ≥ 30% fewer than `claude-only` at equal correctness | the lightest-mode thesis |
| Quota per success (usage-window % before/after) | ≤ the same-provider baseline | where the endpoints expose it; else reported unknown |
| Retries | 0 automatic paid retries (the runner never retries) | |

Failures and trade-offs are reported per case, not only as totals.

## Run plan and quota estimate

1. `bench.py selftest`, `routing`, `gates` (no model calls), done 2026-12-10.
2. Live pass 1: 8 live cases × 3 setups × 1 run = 24 runs (`--max-runs 24`). Rough estimate 1.5–3M tokens
   in total including cache reads, mostly on the Claude Max and ChatGPT plans' 5-hour windows. The limit gate
   is checked before every run; a blocked provider is marked unrun, never forced.
3. Live pass 2 (only if pass 1 is clean): the cases where setups differ, 3 runs each.

Not run without explicit approval (`--approve-spend`): it uses Aaron's subscription quota.
