"""Model-backed evaluation against the golden conversation dataset.

Runs only when model credentials are configured (Vertex AI via ADC or
GOOGLE_API_KEY), e.g. in the CI job that has a Workload Identity binding:

    RUN_AGENT_EVAL=1 pytest tests/test_agent_eval.py
"""

from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.skipif(os.getenv("RUN_AGENT_EVAL") != "1", reason="set RUN_AGENT_EVAL=1 to call the model")


@pytest.mark.asyncio
async def test_golden_conversations():
    from google.adk.evaluation.agent_evaluator import AgentEvaluator

    await AgentEvaluator.evaluate(
        agent_module="capacity_concierge",
        eval_dataset_file_path_or_dir="eval/capacity_concierge.evalset.json",
        num_runs=1,
    )
