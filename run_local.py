"""Local runner demonstrating persistent sessions, memory and human-in-the-loop.

    python run_local.py

* Sessions persist in SQLite (``DatabaseSessionService``) so a conversation
  survives restarts -- swap the URL for Cloud SQL / AlloyDB in production.
* Memory uses ``InMemoryMemoryService`` locally and Vertex AI Memory Bank when
  ``AGENT_ENGINE_ID`` is set.
* When the agent calls the long-running ``request_human_approval`` tool, this
  script pauses and asks YOU (the human approver) to approve or reject, then
  resumes the agent with the decision.
"""

from __future__ import annotations

import asyncio
import os
import uuid

from google.adk.events import Event, EventActions
from google.adk.memory import InMemoryMemoryService
from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService
from google.genai import types

from capacity_concierge.agent import root_agent
from capacity_concierge.config import approval_webhook_token
from capacity_concierge.tools import approval_state_delta

APP_NAME = "capacity_concierge"
USER_ID = "demo-user"


def build_memory_service():
    engine_id = os.getenv("AGENT_ENGINE_ID")
    if engine_id:
        from google.adk.memory import VertexAiMemoryBankService

        return VertexAiMemoryBankService(
            project=os.environ["GOOGLE_CLOUD_PROJECT"],
            location=os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1"),
            agent_engine_id=engine_id,
        )
    return InMemoryMemoryService()


async def run_turn(runner: Runner, session_id: str, message: types.Content) -> list[types.FunctionCall]:
    """Runs one turn, prints agent text, returns pending long-running calls."""
    pending: list[types.FunctionCall] = []
    async for event in runner.run_async(user_id=USER_ID, session_id=session_id, new_message=message):
        if event.content and event.content.parts:
            for part in event.content.parts:
                if part.text and event.author != "user":
                    print(f"[{event.author}] {part.text}")
        for call in event.get_function_calls() or []:
            if event.long_running_tool_ids and call.id in event.long_running_tool_ids:
                pending.append(call)
    return pending


async def main() -> None:
    session_service = DatabaseSessionService(db_url=os.getenv("SESSION_DB_URL", "sqlite:///./sessions.db"))
    runner = Runner(
        agent=root_agent,
        app_name=APP_NAME,
        session_service=session_service,
        memory_service=build_memory_service(),
    )
    session = await session_service.create_session(app_name=APP_NAME, user_id=USER_ID, session_id=str(uuid.uuid4()))
    print("Capacity Request Concierge (synthetic demo). Type 'quit' to exit.")

    while True:
        text = input("you> ").strip()
        if text.lower() in {"quit", "exit"}:
            break
        pending = await run_turn(runner, session.id, types.Content(role="user", parts=[types.Part(text=text)]))

        # ---- Human-in-the-loop: approver decides, then the agent resumes. ----
        for call in pending:
            request_id = call.args.get("request_id")
            print(f"\n*** APPROVAL NEEDED for {request_id} ***\n{call.args.get('summary')}")
            if approval_webhook_token():  # Loaded from Secret Manager; never printed.
                print("(Approver channel notified via webhook.)")
            approved = input("Approve? [y/N] ").strip().lower() == "y"

            current = await session_service.get_session(app_name=APP_NAME, user_id=USER_ID, session_id=session.id)
            await session_service.append_event(
                current,
                Event(
                    author="user",
                    invocation_id=str(uuid.uuid4()),
                    actions=EventActions(state_delta=approval_state_delta(request_id, approved, current.state)),
                ),
            )
            decision = types.Content(
                role="user",
                parts=[
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=call.id,
                            name=call.name,
                            response={"status": "approved" if approved else "rejected", "request_id": request_id},
                        )
                    )
                ],
            )
            await run_turn(runner, session.id, decision)


if __name__ == "__main__":
    asyncio.run(main())
