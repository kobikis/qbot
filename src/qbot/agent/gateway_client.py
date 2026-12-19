"""The agent's one way out: JSON calls to the gateway, carrying the Task's key.

In Docker the calls go over the agent's internal network to the relay; in-process (tests and
`make dev`) the same calls go to the gateway's ASGI app through `transport`, with no socket.
"""

from typing import Any

import httpx

from qbot.agent.protocol import GATEWAY_URL


class GatewayRefused(Exception):
    """The gateway said no. `detail` is its reason, in words the model may read."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


def _detail(response: httpx.Response) -> str:
    try:
        body: Any = response.json()
    except ValueError:
        return f"The gateway answered {response.status_code}."
    if isinstance(body, dict) and isinstance(body.get("detail"), str):  # pyright: ignore[reportUnknownMemberType]
        return str(body["detail"])  # pyright: ignore[reportUnknownArgumentType]
    return f"The gateway answered {response.status_code}."


class GatewayClient:
    def __init__(
        self,
        key: str,
        *,
        base_url: str = GATEWAY_URL,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 120.0,
    ) -> None:
        self.base_url = base_url
        self._client = httpx.AsyncClient(
            base_url=base_url,
            transport=transport,
            headers={"authorization": f"Bearer {key}"},
            timeout=timeout,
            follow_redirects=False,
        )

    async def call(self, path: str, body: dict[str, Any]) -> Any:
        """POSTs `body` as JSON; the JSON answer, or `GatewayRefused` on a 4xx or 5xx."""
        response = await self._client.post(path, json=body)
        if response.status_code >= 400:
            raise GatewayRefused(response.status_code, _detail(response))
        return response.json()

    async def aclose(self) -> None:
        await self._client.aclose()
