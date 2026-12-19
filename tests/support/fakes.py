"""Fakes for the app's outside world, shared by pytest and the e2e app."""

from qbot.secret_store import SecretError, secret_value_problem


class MemorySecretStore:
    """A SecretStore in memory: what the Keychain would hold."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def read(self, name: str) -> str | None:
        return self.values.get(name)

    def write(self, name: str, value: str) -> None:
        problem = secret_value_problem(value)
        if problem is not None:
            raise SecretError(problem)
        self.values[name] = value

    def delete(self, name: str) -> None:
        self.values.pop(name, None)
