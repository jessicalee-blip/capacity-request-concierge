"""Agent graph for the Capacity Request Concierge.

Pattern: Coordinator (router) with three specialist sub-agents.

    capacity_concierge (coordinator, REASONING model)
      ├── intake_agent        (FAST model)  - gather + validate fields
      ├── capacity_analyst    (FAST model)  - quota math + fallback regions
      └── request_manager     (REASONING)   - draft, HITL approval, submit

Model routing: cheap/fast Flash for deterministic, tool-heavy steps; a Pro
model where judgement matters (routing, approval summaries). Both are
configurable with env vars so no model ID is hard-coded in logic.

Context & memory:
  * Session state carries the draft request between agents.
  * ``load_memory`` lets agents recall prior requests (Memory Bank in prod).
  * ``save_session_to_memory`` runs asynchronously after each turn.
  * ``app`` enables ADK event compaction to stop context bloat in long chats.
"""

from __future__ import annotations

import os

from google.adk.agents import LlmAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.tools import FunctionTool, LongRunningFunctionTool, load_memory

from . import guardrails, prompts, tools
from .observability import log_event

FAST_MODEL = os.getenv("FAST_MODEL", "gemini-3.8-flash")
REASONING_MODEL = os.getenv("REASONING_MODEL", "gemini-4-carbon")

_common_callbacks = dict(
    before_model_callback=guardrails.screen_user_input,
    after_model_callback=guardrails.self_check_response,
    before_tool_callback=guardrails.enforce_tool_policy,
)


async def save_session_to_memory(callback_context: CallbackContext) -> None:
    """Asynchronously persists the finished session to the memory service."""
    try:
        invocation = callback_context._invocation_context  # pylint: disable=protected-access
        memory_service = getattr(invocation, "memory_service", None)
        if memory_service is not None:
            await memory_service.add_session_to_memory(invocation.session)
            log_event("memory.saved", session_id=invocation.session.id)
    except Exception as exc:  # Memory must never break the user's turn.
        log_event("memory.save_failed", error=type(exc).__name__)


intake_agent = LlmAgent(
    name="intake_agent",
    model=FAST_MODEL,
    description="Collects and validates project, region, resource, amount and justification.",
    instruction=prompts.INTAKE,
    tools=[FunctionTool(tools.lookup_project), load_memory],
    **_common_callbacks,
)

capacity_analyst = LlmAgent(
    name="capacity_analyst",
    model=FAST_MODEL,
    description="Checks quota headroom and recommends fallback regions.",
    instruction=prompts.ANALYST,
    tools=[FunctionTool(tools.check_project_quota), FunctionTool(tools.recommend_fallback_regions)],
    output_key="app:last_analysis",
    **_common_callbacks,
)

request_manager = LlmAgent(
    name="request_manager",
    model=REASONING_MODEL,
    description="Drafts the request, pauses for human approval when required, then submits.",
    instruction=prompts.REQUEST_MANAGER,
    tools=[
        FunctionTool(tools.draft_capacity_request),
        LongRunningFunctionTool(func=tools.request_human_approval),
        FunctionTool(tools.submit_capacity_request),
    ],
    **_common_callbacks,
)

root_agent = LlmAgent(
    name="capacity_concierge",
    model=REASONING_MODEL,
    description="Coordinator that routes capacity requests to specialist agents.",
    instruction=prompts.COORDINATOR,
    sub_agents=[intake_agent, capacity_analyst, request_manager],
    after_agent_callback=save_session_to_memory,
    **_common_callbacks,
)

# Context compaction + per-agent context caching (ADK Apps API).
try:
    from google.adk.agents.context_cache_config import ContextCacheConfig
    from google.adk.apps import App
    from google.adk.apps.app import EventsCompactionConfig

    app = App(
        name="capacity_concierge",
        root_agent=root_agent,
        # Summarise older turns so long conversations don't bloat the context.
        events_compaction_config=EventsCompactionConfig(compaction_interval=5, overlap_size=1),
        # Cache each agent's stable prefix (constitution + tools) across transfers.
        context_cache_config=ContextCacheConfig(cache_intervals=10, ttl_seconds=1800, min_tokens=1024),
    )
except ImportError:  # pragma: no cover
    app = None
