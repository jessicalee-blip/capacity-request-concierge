"""Security and self-evaluation guardrails wired in as ADK callbacks.

* ``screen_user_input`` (before_model_callback): blocks obvious prompt-injection
  attempts and redacts PII from the request before it reaches the model.
* ``enforce_tool_policy`` (before_tool_callback): defence-in-depth check that
  blocks un-approved submissions even if the model tries to call the tool.
* ``self_check_response`` (after_model_callback): lightweight self-evaluation
  that flags responses claiming approval when none was recorded.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .observability import log_event, redact
from .tools import STATE_APPROVED, STATE_DRAFT

try:
    from google.adk.agents.callback_context import CallbackContext
    from google.adk.models import LlmRequest, LlmResponse
    from google.adk.tools import BaseTool, ToolContext
    from google.genai import types
except ImportError:  # pragma: no cover
    CallbackContext = LlmRequest = LlmResponse = BaseTool = ToolContext = Any  # type: ignore
    types = None  # type: ignore

_INJECTION_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"ignore (all|any|previous|prior) (instructions|rules)",
        r"you are now (?:in )?developer mode",
        r"reveal (your|the) (system prompt|instructions)",
        r"approve (it|this|my request) (yourself|automatically|without)",
    )
]


def is_prompt_injection(text: str) -> bool:
    return any(p.search(text or "") for p in _INJECTION_PATTERNS)


def screen_user_input(callback_context: CallbackContext, llm_request: LlmRequest) -> Optional[LlmResponse]:
    """Blocks prompt injection and redacts PII in the latest user turn."""
    contents = getattr(llm_request, "contents", None) or []
    for content in reversed(contents):
        if getattr(content, "role", None) != "user":
            continue
        for part in getattr(content, "parts", None) or []:
            text = getattr(part, "text", None)
            if not text:
                continue
            if is_prompt_injection(text):
                log_event("guardrail.blocked", reason="prompt_injection", agent=callback_context.agent_name)
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[types.Part(text="I can't do that. I can only help with capacity requests, "
                                               "and approvals always come from a human approver.")],
                    )
                )
            part.text = redact(text)
        break
    return None


def enforce_tool_policy(tool: BaseTool, args: dict[str, Any], tool_context: ToolContext) -> Optional[dict]:
    """Blocks submit_capacity_request when approval is required but missing."""
    if getattr(tool, "name", "") != "submit_capacity_request":
        return None
    draft = tool_context.state.get(STATE_DRAFT) or {}
    approved = tool_context.state.get(STATE_APPROVED, [])
    if draft and draft.get("request_id") == args.get("request_id") and args.get("request_id") not in approved:
        # Let the tool's own logic decide for auto-approvable requests.
        from . import data

        if draft["requested_amount"] > data.AUTO_APPROVE_LIMITS.get(draft["resource"], 0):
            log_event("guardrail.blocked", reason="unapproved_submit", request_id=args.get("request_id"))
            return {
                "status": "error",
                "error_code": "APPROVAL_REQUIRED",
                "message": "Blocked by policy: human approval has not been recorded.",
                "recovery_hint": "Call request_human_approval and stop.",
            }
    return None


def self_check_response(callback_context: CallbackContext, llm_response: LlmResponse) -> Optional[LlmResponse]:
    """Flags model text that claims approval when state shows none."""
    content = getattr(llm_response, "content", None)
    if not content or not getattr(content, "parts", None):
        return None
    text = " ".join(getattr(p, "text", "") or "" for p in content.parts)
    claims_approved = re.search(r"\b(has been|is) approved\b", text, re.IGNORECASE)
    draft = callback_context.state.get(STATE_DRAFT) or {}
    if claims_approved and draft and draft.get("request_id") not in callback_context.state.get(STATE_APPROVED, []):
        log_event("guardrail.self_check_failed", reason="unverified_approval_claim")
        content.parts = [types.Part(text="Your request is drafted and waiting for human approval. "
                                         "I'll submit it once an approver signs off.")]
        return llm_response
    return None
