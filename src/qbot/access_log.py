"""The service's log says which path was asked for, never the query after it: an MCP sign-in
comes back with its one-time code there (`/settings/connections/signed-in?code=…`), and a search
with the Owner's words (`/api/notes?q=…`)."""

import logging


class PathOnly(logging.Filter):
    """Cuts the query from uvicorn's access lines, whose arguments are the client's address, the
    method, the path with its query, the HTTP version and the status."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                arg.partition("?")[0] if isinstance(arg, str) else arg for arg in record.args
            )
        return True


_PATH_ONLY = PathOnly()


def log_paths_only() -> None:
    """However the app is served (the service, `make dev`, the e2e server); again changes
    nothing, since a logger keeps one of the same filter."""
    logging.getLogger("uvicorn.access").addFilter(_PATH_ONLY)
