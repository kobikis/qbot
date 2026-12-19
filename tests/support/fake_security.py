"""A stand-in for macOS's `security` CLI with an in-memory keychain: tests never touch a real one.

It behaves as `security` does for what qbot uses:
- `find-generic-password -s -a -w` prints the password and a newline, or exits 44;
- `add-generic-password -s -a -w|-X [-U]` stores one (`-X` takes hex), or exits 45 if it exists
  without `-U`;
- `delete-generic-password -s -a` removes one, or exits 44;
- `-i` runs the commands on stdin, one per line, and exits with the first failure's code.
"""

from collections.abc import Sequence

from qbot.secret_store.keychain import SecurityResult


class FakeSecurity:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}
        # Every command line exactly as `ps` would show it.
        self.argv: list[list[str]] = []
        # What each command got on stdin.
        self.stdin: list[str] = []
        # Set to make every command fail like this.
        self.fail_with: SecurityResult | None = None

    def __call__(self, args: Sequence[str], stdin: str | None) -> SecurityResult:
        self.argv.append(list(args))
        if stdin is not None:
            self.stdin.append(stdin)
        if self.fail_with is not None:
            return self.fail_with
        if args and args[0] == "-i":
            for line in (stdin or "").splitlines():
                if line.strip():
                    result = self._run(line.split())
                    if result.code != 0:
                        return result
            return SecurityResult(0, "", "")
        return self._run(list(args))

    def _run(self, args: list[str]) -> SecurityResult:
        command, rest = args[0], args[1:]

        def flag(name: str) -> str | None:
            return rest[rest.index(name) + 1] if name in rest else None

        service, account = flag("-s"), flag("-a")
        if service is None or account is None:
            return SecurityResult(1, "", "security: missing -s or -a")
        key = (service, account)
        not_found = SecurityResult(
            44, "", "security: The specified item could not be found in the keychain."
        )
        if command == "find-generic-password":
            if key not in self.items:
                return not_found
            return SecurityResult(0, f"{self.items[key]}\n", "")
        if command == "add-generic-password":
            hex_value = flag("-X")
            value = bytes.fromhex(hex_value).decode() if hex_value is not None else flag("-w")
            if value is None:
                return SecurityResult(1, "", "security: missing -w")
            if key in self.items and "-U" not in rest:
                return SecurityResult(45, "", "security: The specified item already exists.")
            self.items[key] = value
            return SecurityResult(0, "", "")
        if command == "delete-generic-password":
            if self.items.pop(key, None) is None:
                return not_found
            return SecurityResult(0, "password has been deleted.\n", "")
        return SecurityResult(1, "", f"security: unknown command {command}")
