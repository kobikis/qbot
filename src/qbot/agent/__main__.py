"""`python -m qbot.agent`: the container's entry point.

It reads one `TaskRequest` from stdin (a JSON line, holding the Task's gateway key), runs it, and
writes `AgentEvent`s to stdout as JSON lines. Its log goes to stderr. It reads no env var and no
file for its credentials: there are none to read.
"""

import asyncio
import sys

from qbot.agent.gateway_client import GatewayClient
from qbot.agent.model import gateway_models
from qbot.agent.protocol import AgentEvent, TaskRequest
from qbot.agent.run import run_task


async def _emit(event: AgentEvent) -> None:
    sys.stdout.write(event.model_dump_json() + "\n")
    sys.stdout.flush()


async def main() -> None:
    line = sys.stdin.readline()
    sys.stdin.close()
    request = TaskRequest.model_validate_json(line)
    gateway = GatewayClient(request.key)
    models = gateway_models(request)
    try:
        await run_task(
            request,
            gateway=gateway,
            model=models.main,
            subagent_model=models.subagent,
            emit=_emit,
        )
    finally:
        await gateway.aclose()


if __name__ == "__main__":
    asyncio.run(main())
