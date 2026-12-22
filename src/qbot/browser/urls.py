"""Which addresses the Browser opens (ADR-0007): public `https://` pages only, as `qbot.mcp.net`
holds MCP servers to. This is the check by the address's text, before anything is asked of the
browser; the filtering proxy checks every address a name resolves to, for every connection the
browser makes, redirects and a page's own scripts included (`qbot.browser.proxy`)."""

from urllib.parse import urlsplit

from qbot.mcp.net import could_be_public

MAX_URL = 2000
HTTPS_ONLY = "The Browser opens https:// pages only."
NOT_AN_ADDRESS = "That isn't a page's address: the Browser opens full https:// addresses."
NO_CREDENTIALS = "The Browser never opens an address with a user name or password in it."
PORT_443_ONLY = "The Browser reaches https:// on its usual port (443) only."


def not_public(host: str) -> str:
    return (
        f"{host[:100]} isn't on the public internet: the Browser never opens this Mac, the "
        "local network, the tailnet or Docker."
    )


def url_problem(url: str) -> str | None:
    """Why the Browser won't open `url`, in words for the model; None if it may."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return NOT_AN_ADDRESS
    if len(url) > MAX_URL or not parts.scheme or not parts.netloc or parts.hostname is None:
        return NOT_AN_ADDRESS
    if parts.scheme.lower() != "https":
        return HTTPS_ONLY
    if parts.username is not None or parts.password is not None:
        return NO_CREDENTIALS
    if port not in (None, 443):
        return PORT_443_ONLY
    if not could_be_public(parts.hostname):
        return not_public(parts.hostname)
    return None
