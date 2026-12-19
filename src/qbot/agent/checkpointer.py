"""The agent's LangGraph checkpointer: it saves into the app's database through the gateway
(ADR-0002), so a dead or rebuilt container loses nothing.

The gateway stores what it is given as opaque blobs and never decodes them. It also decides the
thread: every call is for the thread of the Task whose key it carries, whatever `thread_id` the
config names, so one Task can't read or write another's state.

Only the async API is served: the agent runs its graph with `astream`.
"""

import base64
from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)

from qbot.agent.gateway_client import GatewayClient

_SYNC = "The gateway checkpointer is async only: run the graph with astream or ainvoke."


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text, validate=True)


def _ns(config: RunnableConfig) -> str:
    return str(config.get("configurable", {}).get("checkpoint_ns", ""))


def _thread(config: RunnableConfig) -> str:
    return str(config.get("configurable", {}).get("thread_id", ""))


class GatewayCheckpointSaver(BaseCheckpointSaver[int]):
    def __init__(self, gateway: GatewayClient) -> None:
        super().__init__()
        self._gateway = gateway

    def _tuple(self, thread_id: str, row: dict[str, Any]) -> CheckpointTuple:
        ns = str(row["checkpoint_ns"])
        checkpoint: Checkpoint = self.serde.loads_typed((row["type"], _unb64(row["checkpoint"])))
        metadata: CheckpointMetadata = self.serde.loads_typed(
            (row["metadata_type"], _unb64(row["metadata"]))
        )
        writes = [
            (w["task_id"], w["channel"], self.serde.loads_typed((w["type"], _unb64(w["value"]))))
            for w in row["writes"]
        ]
        parent = row.get("parent_id")
        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": ns,
                    "checkpoint_id": row["checkpoint_id"],
                }
            },
            checkpoint=checkpoint,
            metadata=metadata,
            parent_config=(
                {
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": ns,
                        "checkpoint_id": parent,
                    }
                }
                if parent
                else None
            ),
            pending_writes=writes,
        )

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        answer = await self._gateway.call(
            "/checkpoints/get",
            {"checkpoint_ns": _ns(config), "checkpoint_id": get_checkpoint_id(config)},
        )
        row = answer.get("checkpoint")
        return None if row is None else self._tuple(_thread(config), row)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        thread_id = _thread(config) if config is not None else ""
        body: dict[str, Any] = {
            "checkpoint_ns": None if config is None else _ns(config),
            "before": None if before is None else get_checkpoint_id(before),
        }
        answer = await self._gateway.call("/checkpoints/list", body)
        yielded = 0
        for row in answer["checkpoints"]:
            found = self._tuple(thread_id, row)
            if filter and any(found.metadata.get(k) != v for k, v in filter.items()):
                continue
            yield found
            yielded += 1
            if limit is not None and yielded >= limit:
                return

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        kind, blob = self.serde.dumps_typed(checkpoint)
        meta_kind, meta = self.serde.dumps_typed(get_checkpoint_metadata(config, metadata))
        ns = _ns(config)
        await self._gateway.call(
            "/checkpoints/put",
            {
                "checkpoint_ns": ns,
                "checkpoint_id": checkpoint["id"],
                "parent_id": get_checkpoint_id(config),
                "type": kind,
                "checkpoint": _b64(blob),
                "metadata_type": meta_kind,
                "metadata": _b64(meta),
            },
        )
        return {
            "configurable": {
                "thread_id": _thread(config),
                "checkpoint_ns": ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        items: list[dict[str, Any]] = []
        for idx, (channel, value) in enumerate(writes):
            kind, blob = self.serde.dumps_typed(value)
            items.append(
                {
                    "idx": WRITES_IDX_MAP.get(channel, idx),
                    "channel": channel,
                    "type": kind,
                    "value": _b64(blob),
                }
            )
        await self._gateway.call(
            "/checkpoints/writes",
            {
                "checkpoint_ns": _ns(config),
                "checkpoint_id": get_checkpoint_id(config),
                "task_id": task_id,
                "task_path": task_path,
                "writes": items,
            },
        )

    async def adelete_thread(self, thread_id: str) -> None:
        raise NotImplementedError("Only the app deletes a Conversation's state.")

    # LangGraph's sync API: not used by the agent.
    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        raise NotImplementedError(_SYNC)

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        raise NotImplementedError(_SYNC)

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        raise NotImplementedError(_SYNC)

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        raise NotImplementedError(_SYNC)
