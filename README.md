# Capacity Request Concierge (synthetic ADK multi-agent demo)

A toy **Enterprise Agent** built with the [Agent Development Kit (ADK)](https://google.github.io/adk-docs/).
Engineers at *Acme Widgets* (a fictional company) ask for more cloud capacity; a team of agents
validates the request, checks quota headroom, recommends fallback regions, drafts the request,
**pauses for a human approver**, and only then submits it.

> **All data is synthetic.** No real companies, customers, systems, credentials or internal URLs are used.

## Architecture

```
user ──► capacity_concierge (coordinator, REASONING_MODEL)
            ├── intake_agent      (FAST_MODEL)       lookup_project, load_memory
            ├── capacity_analyst  (FAST_MODEL)       check_project_quota, recommend_fallback_regions
            └── request_manager   (REASONING_MODEL)  draft_capacity_request,
                                                     request_human_approval  ◄── long-running (HITL)
                                                     submit_capacity_request ◄── hard approval gate
callbacks on every agent: screen_user_input · enforce_tool_policy · self_check_response
```

## How this maps to the AgentOps rubric

| Pillar | Where to look |
| --- | --- |
| **Tool & interface design** | `capacity_concierge/tools.py`: verb-first names, full docstrings with JSON return schemas, a consistent `status` envelope, and guided-recovery errors (`error_code` + `recovery_hint`). |
| **Context & memory** | `prompts.py`: per-agent "constitution" system prompts. `agent.py`: shared session state (`app:current_request`), `output_key`, `load_memory`, async `save_session_to_memory` callback, ADK **event compaction** via `App(events_compaction_config=...)`. `run_local.py`: persistent `DatabaseSessionService` (SQLite → Cloud SQL) and Vertex AI **Memory Bank** when `AGENT_ENGINE_ID` is set. |
| **Orchestration & logic** | Coordinator pattern with 3 specialist sub-agents; Flash vs Pro **model routing** (`FAST_MODEL` / `REASONING_MODEL`); security guardrails (`guardrails.py`: prompt-injection screen, PII scrub, policy gate); self-evaluation (`self_check_response`); explicit **human-in-the-loop** stop via `LongRunningFunctionTool`. |
| **Observability & tracing** | `observability.py`: one-line **structured JSON logs**, **intent → outcome** events per tool call, **OpenTelemetry** spans nested inside ADK's own traces (export with `--trace_to_cloud`), and **PII redaction** before anything is logged or traced. |
| **Infrastructure & CI/CD** | `eval/`: golden tool dataset + ADK evalset; `tests/`: offline pytest suite run by GitHub Actions (`.github/workflows/ci.yml`); `terraform/`: APIs, least-privilege service account, staging bucket, **Secret Manager** secret; `config.py`: secrets resolved from Secret Manager at runtime, zero hardcoded keys. |

## Quick start

```bash
uv venv --python 3.12 && source .venv/bin/activate
uv pip install -e ".[dev]"
cp .env.example .env          # fill in your sandbox project
gcloud auth application-default login

pytest -q                     # offline tests (no model calls)
adk web                       # browser dev UI, pick "capacity_concierge"
python run_local.py           # CLI demo with interactive human approval
```

Try: *"I need 8 GPUs in us-central1 for acme-ml-train to train our Q3 model."*
The analyst finds a shortfall, suggests `europe-west4`, the manager drafts the request, and
`run_local.py` asks **you** to approve before anything is submitted.

## Human-in-the-loop

`request_human_approval` is a `LongRunningFunctionTool`: it returns `pending_approval` and the
agent stops. The approver's decision is written to session state (`approval_state_delta`) and sent
back as a `FunctionResponse`. `submit_capacity_request` and the `enforce_tool_policy` callback both
refuse un-approved submissions, so the model cannot bypass the human even if prompted to.

## Evaluation

```bash
pytest -q                                                   # golden tool dataset + guardrails
adk eval capacity_concierge eval/capacity_concierge.evalset.json --config_file_path eval/test_config.json
RUN_AGENT_EVAL=1 pytest tests/test_agent_eval.py            # same evalset via pytest
```

## Deploy

```bash
# 1. Infrastructure
cp terraform/terraform.tfvars.example terraform/terraform.tfvars   # set project_id
terraform -chdir=terraform init && terraform -chdir=terraform apply
printf '%s' "$TOKEN" | gcloud secrets versions add approval-webhook-token --data-file=-

# 2. Agent Runtime (Vertex AI Agent Engine)
adk deploy agent_engine \
  --project "$GOOGLE_CLOUD_PROJECT" --region us-central1 \
  --staging_bucket "$(terraform -chdir=terraform output -raw staging_bucket)" \
  --trace_to_cloud \
  --display_name "Capacity Request Concierge" \
  capacity_concierge
```

The Agents CLI (`uvx google-agents-cli --help`) can scaffold and deploy the same package; check
`--help` for the current flags in your version.

## Project layout

```
capacity_concierge/   agent.py · tools.py · prompts.py · guardrails.py · observability.py · config.py · data.py
eval/                 golden_tool_cases.json · capacity_concierge.evalset.json · test_config.json
tests/                test_tools_and_guardrails.py · test_agent_eval.py
terraform/            main.tf · variables.tf · outputs.tf
run_local.py          persistent sessions + memory + interactive approval
```

## License

Apache 2.0
