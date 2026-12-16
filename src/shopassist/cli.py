"""Chat from the terminal.

  python -m shopassist.cli            # in-process, no server (rules backend unless SHOPASSIST_BACKEND=claude)
  python -m shopassist.cli --temporal # through a running Temporal server and worker
"""

from __future__ import annotations

import argparse
import asyncio
import os
import uuid

from shopassist.models import SessionInput, TurnRequest, TurnResult


def show(r: TurnResult, verbose: bool) -> None:
    print(f"\nassistant> {r.reply}\n")
    if verbose:
        calls = ", ".join(f"{s.name}({s.backend},{s.ms:.0f}ms)" for s in r.stats)
        print(f"  [path={r.path.value} intent={r.intent.value} model_slots={r.model_slot_calls} "
              f"fallbacks={r.fallbacks or '-'} flags={r.flags or '-'}]\n  [{calls}]\n")


async def local_chat(verbose: bool) -> None:
    from shopassist.local import LocalSession

    s = LocalSession(f"cli-{uuid.uuid4().hex[:6]}")
    print(f"Local session, backend={s.services.backend}. Type 'quit' to exit.")
    while (msg := input("you> ").strip()) not in ("quit", "exit"):
        if msg:
            show(await s.send(msg), verbose)
    await s.flush()


async def temporal_chat(verbose: bool) -> None:
    from temporalio.client import Client, WithStartWorkflowOperation
    from temporalio.common import WorkflowIDConflictPolicy

    from shopassist.codec import data_converter
    from shopassist.guardrails import sanitize
    from shopassist.workflow import TASK_QUEUE, ShoppingSessionWorkflow

    client = await Client.connect(os.environ.get("TEMPORAL_ADDRESS", "localhost:7233"),
                                  data_converter=data_converter())
    sid = f"cli-{uuid.uuid4().hex[:6]}"
    print(f"Temporal session shop-{sid}. Type 'quit' to exit.")
    while (msg := input("you> ").strip()) not in ("quit", "exit"):
        if not msg:
            continue
        start = WithStartWorkflowOperation(
            ShoppingSessionWorkflow.run, SessionInput(session_id=sid), id=f"shop-{sid}",
            task_queue=TASK_QUEUE, id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING)
        turn_id = uuid.uuid4().hex
        msg = sanitize(msg).text  # redact at the edge: the Update argument is recorded in history as sent
        r = await client.execute_update_with_start_workflow(
            ShoppingSessionWorkflow.send_message, TurnRequest(session_id=sid, turn_id=turn_id, message=msg),
            start_workflow_operation=start, id=turn_id)
        show(r, verbose)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--temporal", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    asyncio.run(temporal_chat(a.verbose) if a.temporal else local_chat(a.verbose))


if __name__ == "__main__":
    main()
