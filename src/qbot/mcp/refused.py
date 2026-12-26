"""What the Owner is told when something about an MCP connection can't be done."""


class McpRefused(Exception):
    """What the Owner asked can't be done: the words say why, `status` is the HTTP status."""

    def __init__(self, words: str, status: int = 400) -> None:
        super().__init__(words)
        self.words = words
        self.status = status
