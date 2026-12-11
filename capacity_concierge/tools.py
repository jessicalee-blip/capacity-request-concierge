"""Tools for the Capacity Request Concierge.

Design rules applied to every tool:
  * Descriptive, verb-first names (``check_project_quota``, not ``quota``).
  * Full docstrings: ADK sends these to the model as the tool description.
  * Typed arguments + a consistent JSON response envelope:
        {"status": "success" | "error" | "pending_approval", ...}
  * Guided-recovery errors: every error tells the model WHAT went wrong and
    HOW to fix it (``error_code`` + ``recovery_hint``), so it can self-correct
    instead of hallucinating.
  * Every call is traced and logged (intent -> outcome) with PII redaction.

All data is synthetic (see ``data.py``).
"""

from __future__ import annotations

import uuid
from typing import Any

from . import data
from .observability import traced_tool

try:
    from google.adk.tools import ToolContext
except ImportError:  # pragma: no cover - lets unit tests run without ADK.
    ToolContext = Any  # type: ignore[misc,assignment]

# Session-state keys (prefixed so they are easy to find in traces).
STATE_DRAFT = "app:current_request"
STATE_APPROVED = "app:approved_request_ids"


def _error(code: str, message: str, recovery_hint: str, **extra: Any) -> dict[str, Any]:
    return {
        "status": "error",
        "error_code": code,
        "message": message,
        "recovery_hint": recovery_hint,
        **extra,
    }


def lookup_project(project_id: str) -> dict[str, Any]:
    """Looks up ownership metadata for a (synthetic) Acme Widgets project.

    Use this FIRST to confirm a project exists before checking quota or
    drafting a capacity request.

    Args:
        project_id: The project identifier, e.g. "acme-web-prod".

    Returns:
        JSON object. On success:
          {"status": "success", "project_id": str, "owner_team": str,
           "cost_center": str, "environment": "production" | "development"}
        On failure:
          {"status": "error", "error_code": "PROJECT_NOT_FOUND",
           "message": str, "recovery_hint": str, "known_projects": [str]}
    """
    with traced_tool("lookup_project", "confirm project exists", {"project_id": project_id}) as outcome:
        project = data.PROJECTS.get(project_id.strip().lower())
        if project is None:
            outcome["status"] = "error"
            return _error(
                "PROJECT_NOT_FOUND",
                f"No project named '{project_id}'.",
                "Ask the user to confirm the project ID, or pick one of known_projects.",
                known_projects=sorted(data.PROJECTS),
            )
        outcome["status"] = "success"
        return {"status": "success", "project_id": project_id, **project}


def check_project_quota(project_id: str, region: str, resource: str, requested_amount: int) -> dict[str, Any]:
    """Checks whether a project has quota headroom for an additional request.

    Args:
        project_id: The project identifier, e.g. "acme-web-prod".
        region: A cloud region, e.g. "us-central1".
        resource: The resource type. One of: "vcpu", "gpu".
        requested_amount: Additional units needed (positive integer).

    Returns:
        JSON object. On success:
          {"status": "success", "limit": int, "in_use": int, "available": int,
           "requested_amount": int, "fits_in_current_quota": bool,
           "shortfall": int}
        On failure:
          {"status": "error", "error_code": "INVALID_RESOURCE" |
           "INVALID_AMOUNT" | "QUOTA_NOT_FOUND", "message": str,
           "recovery_hint": str}
    """
    args = {"project_id": project_id, "region": region, "resource": resource, "requested_amount": requested_amount}
    with traced_tool("check_project_quota", "measure quota headroom", args) as outcome:
        resource = resource.strip().lower()
        if resource not in data.SUPPORTED_RESOURCES:
            outcome["status"] = "error"
            return _error(
                "INVALID_RESOURCE",
                f"Unsupported resource '{resource}'.",
                f"Use one of {list(data.SUPPORTED_RESOURCES)}.",
            )
        if not isinstance(requested_amount, int) or requested_amount <= 0:
            outcome["status"] = "error"
            return _error(
                "INVALID_AMOUNT",
                "requested_amount must be a positive integer.",
                "Ask the user how many units they need and pass a whole number > 0.",
            )
        key = (project_id, region, resource)
        if key not in data.QUOTAS:
            outcome["status"] = "error"
            return _error(
                "QUOTA_NOT_FOUND",
                f"No {resource} quota on record for {project_id} in {region}.",
                "Call recommend_fallback_regions to find a region with headroom, "
                "or confirm the region with the user.",
            )
        limit, in_use = data.QUOTAS[key]
        available = limit - in_use
        fits = requested_amount <= available
        outcome.update(status="success", fits=fits)
        return {
            "status": "success",
            "limit": limit,
            "in_use": in_use,
            "available": available,
            "requested_amount": requested_amount,
            "fits_in_current_quota": fits,
            "shortfall": max(0, requested_amount - available),
        }


def recommend_fallback_regions(resource: str, exclude_region: str = "", top_n: int = 2) -> dict[str, Any]:
    """Recommends alternative regions with the most capacity headroom.

    Use this when the preferred region is constrained (low headroom or a
    quota shortfall) so the request can be designed for obtainability.

    Args:
        resource: One of "vcpu", "gpu".
        exclude_region: A region to leave out (usually the constrained one).
        top_n: How many regions to return (1-5).

    Returns:
        JSON object:
          {"status": "success", "resource": str,
           "recommendations": [{"region": str, "headroom_score": int}]}
        or {"status": "error", "error_code": "INVALID_RESOURCE", ...}
    """
    args = {"resource": resource, "exclude_region": exclude_region, "top_n": top_n}
    with traced_tool("recommend_fallback_regions", "find regions with headroom", args) as outcome:
        scores = data.REGION_HEADROOM.get(resource.strip().lower())
        if scores is None:
            outcome["status"] = "error"
            return _error(
                "INVALID_RESOURCE",
                f"Unsupported resource '{resource}'.",
                f"Use one of {list(data.SUPPORTED_RESOURCES)}.",
            )
        top_n = max(1, min(5, int(top_n)))
        ranked = sorted(
            ({"region": r, "headroom_score": s} for r, s in scores.items() if r != exclude_region),
            key=lambda item: item["headroom_score"],
            reverse=True,
        )[:top_n]
        outcome["status"] = "success"
        return {"status": "success", "resource": resource, "recommendations": ranked}


def draft_capacity_request(
    project_id: str,
    region: str,
    resource: str,
    requested_amount: int,
    business_justification: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Drafts a capacity request and stores it in session state.

    Call only after lookup_project and check_project_quota succeed.

    Args:
        project_id: The project identifier.
        region: Target region.
        resource: One of "vcpu", "gpu".
        requested_amount: Units requested (positive integer).
        business_justification: One or two sentences on why capacity is needed.

    Returns:
        JSON object:
          {"status": "success", "request_id": str, "requires_human_approval": bool,
           "request": {...}}
        or {"status": "error", "error_code": "MISSING_JUSTIFICATION", ...}
    """
    args = {
        "project_id": project_id,
        "region": region,
        "resource": resource,
        "requested_amount": requested_amount,
        "business_justification": business_justification,
    }
    with traced_tool("draft_capacity_request", "draft request for approval", args) as outcome:
        if len(business_justification.strip()) < 15:
            outcome["status"] = "error"
            return _error(
                "MISSING_JUSTIFICATION",
                "A business justification of at least one full sentence is required.",
                "Ask the user why they need this capacity (launch, migration, growth, etc.).",
            )
        request_id = f"CR-{uuid.uuid4().hex[:8].upper()}"
        auto_limit = data.AUTO_APPROVE_LIMITS.get(resource, 0)
        request = {"request_id": request_id, **args}
        requires_approval = requested_amount > auto_limit
        tool_context.state[STATE_DRAFT] = request
        outcome.update(status="success", request_id=request_id, requires_approval=requires_approval)
        return {
            "status": "success",
            "request_id": request_id,
            "requires_human_approval": requires_approval,
            "request": request,
        }


def request_human_approval(request_id: str, summary: str, tool_context: ToolContext) -> dict[str, Any]:
    """Pauses the workflow and asks a human approver to approve or reject.

    This is a LONG-RUNNING tool: it returns "pending_approval" immediately and
    the agent MUST stop and wait. The approver's decision arrives later as the
    function response (see README "Human-in-the-loop").

    Args:
        request_id: The ID returned by draft_capacity_request.
        summary: A short, plain-language summary for the approver.

    Returns:
        {"status": "pending_approval", "request_id": str, "ticket_id": str}
        or {"status": "error", "error_code": "UNKNOWN_REQUEST", ...}
    """
    args = {"request_id": request_id, "summary": summary}
    with traced_tool("request_human_approval", "pause for human approval", args) as outcome:
        draft = tool_context.state.get(STATE_DRAFT) or {}
        if draft.get("request_id") != request_id:
            outcome["status"] = "error"
            return _error(
                "UNKNOWN_REQUEST",
                f"No drafted request with ID {request_id}.",
                "Call draft_capacity_request first and use the request_id it returns.",
            )
        outcome["status"] = "pending_approval"
        return {"status": "pending_approval", "request_id": request_id, "ticket_id": f"APPROVAL-{request_id}"}


def approval_state_delta(request_id: str, approved: bool, current_state: dict[str, Any]) -> dict[str, Any]:
    """Builds the session-state delta for a human approver's decision.

    This is NOT exposed to the model as a tool: only the human approval path
    (see ``run_local.py``) may record approvals.
    """
    approved_ids = list(current_state.get(STATE_APPROVED, []))
    if approved and request_id not in approved_ids:
        approved_ids.append(request_id)
    return {STATE_APPROVED: approved_ids}


def submit_capacity_request(request_id: str, tool_context: ToolContext) -> dict[str, Any]:
    """Submits a drafted capacity request to the (synthetic) planning queue.

    HARD GUARDRAIL: refuses to submit anything that needed human approval
    but has not been approved -- regardless of what the model asks for.

    Args:
        request_id: The ID returned by draft_capacity_request.

    Returns:
        {"status": "success", "request_id": str, "queue_position": int}
        or {"status": "error", "error_code": "APPROVAL_REQUIRED" |
            "UNKNOWN_REQUEST", "message": str, "recovery_hint": str}
    """
    with traced_tool("submit_capacity_request", "submit approved request", {"request_id": request_id}) as outcome:
        draft = tool_context.state.get(STATE_DRAFT) or {}
        if draft.get("request_id") != request_id:
            outcome["status"] = "error"
            return _error(
                "UNKNOWN_REQUEST",
                f"No drafted request with ID {request_id}.",
                "Call draft_capacity_request first.",
            )
        needs_approval = draft["requested_amount"] > data.AUTO_APPROVE_LIMITS.get(draft["resource"], 0)
        if needs_approval and request_id not in tool_context.state.get(STATE_APPROVED, []):
            outcome["status"] = "error"
            return _error(
                "APPROVAL_REQUIRED",
                f"{request_id} needs human approval before submission.",
                "Call request_human_approval and STOP until a decision is recorded.",
            )
        outcome["status"] = "success"
        return {"status": "success", "request_id": request_id, "queue_position": 3}
