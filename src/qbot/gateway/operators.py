"""Who runs a server qbot sends calls to: an MCP connection's **operator** (ADR-0004).

A private read from one connection doesn't close another's On tools when the two have the same
operator, since that operator already holds what was read. It is a security boundary, so every
doubt splits operators apart, never joins them. Ported from software-factory's `mcpOperator`
(#256), with its tests (`tests/test_operators.py`).

The operator is the registrable domain of the URL's host (`gmailmcp.googleapis.com` →
`googleapis.com`), except:
- on shared hosting, where anyone gets a name (`alice.vercel.app`), it is the whole host, with
  its port;
- on a host that serves many operators' servers by path (`server.smithery.ai/@alice/…`), it is
  the host and the path's first part;
- for `localhost`, an IP address or a single-label host, it is the whole host, with its port.
A URL that doesn't parse is its own operator.
"""

import re
from urllib.parse import urlsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}
_IPV4 = re.compile(r"^\d+\.\d+\.\d+\.\d+$")


def mcp_operator(url: str) -> str:
    """The operator of the server at `url` (see the module's docstring)."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return url
    if not parts.scheme or not parts.netloc or parts.hostname is None:
        return url
    hostname = parts.hostname.lower().removesuffix(".")
    if ":" in hostname:
        hostname = f"[{hostname}]"  # IPv6, written as a URL writes it.
    shown_port = "" if port is None or _DEFAULT_PORTS.get(parts.scheme) == port else f":{port}"
    whole = f"{hostname}{shown_port}"
    if (
        hostname in ("", "localhost")
        or hostname.endswith(".localhost")
        or hostname.startswith("[")
        or _IPV4.match(hostname)
        or "." not in hostname
    ):
        return whole
    registrable = _registrable_domain(hostname)
    if registrable in SHARED_HOSTING:
        return whole
    if registrable in PATH_HOSTED:
        first = next((part for part in parts.path.split("/") if part), None)
        return whole if first is None else f"{whole}/{first}"
    return registrable


def _registrable_domain(hostname: str) -> str:
    """The public suffix and one label before it, or the whole host when it is a public suffix
    itself."""
    labels = hostname.split(".")
    suffix = _public_suffix_labels(labels)
    return hostname if len(labels) <= suffix else ".".join(labels[-(suffix + 1) :])


def _public_suffix_labels(labels: list[str]) -> int:
    """How many labels the host's public suffix has: two for a listed or likely multi-label
    suffix, else one."""
    if len(labels) < 2:
        return 1
    second, top = labels[-2], labels[-1]
    if f"{second}.{top}" in MULTI_LABEL_SUFFIXES:
        return 2
    # A generic second level under a country code (co.xx, com.xx, org.xx…) is taken as a suffix
    # even when unlisted: a wrong guess only splits one operator in two, never joins two.
    return 2 if len(top) == 2 and second in GENERIC_SECOND_LEVELS else 1


# Second-level names that country codes commonly hand out under, as public suffixes.
GENERIC_SECOND_LEVELS = frozenset(
    {"ac", "co", "com", "edu", "gen", "go", "gob", "gov", "gv", "id", "ltd", "me", "mil", "ne"}
    | {"net", "nic", "or", "org", "plc", "sch"}
)

# Multi-label public suffixes beyond those GENERIC_SECOND_LEVELS already covers.
MULTI_LABEL_SUFFIXES = frozenset(
    {"co.uk", "org.uk", "ac.uk", "gov.uk", "com.au", "net.au", "org.au", "co.nz", "co.jp"}
    | {"ne.jp", "or.jp", "co.kr", "com.br", "com.cn", "com.hk", "com.sg", "com.tw", "com.mx"}
    | {"co.in", "co.za", "co.il", "com.tr"}
)

# Hosting where anyone gets a name under the domain: the whole host is the operator.
SHARED_HOSTING = frozenset(
    {"vercel.app", "netlify.app", "workers.dev", "pages.dev", "herokuapp.com", "onrender.com"}
    | {"fly.dev", "github.io", "ngrok-free.app", "ngrok-free.dev", "ngrok.io", "ngrok.app"}
    | {"ngrok.dev", "trycloudflare.com", "run.app", "appspot.com", "cloudfunctions.net"}
    | {"azurewebsites.net", "amazonaws.com", "cloudfront.net", "railway.app", "deno.dev"}
    | {"deno.net", "replit.app", "modal.run", "web.app", "firebaseapp.com", "gitlab.io"}
    | {"glitch.me", "supabase.co", "val.run"}
)

# Hosts that serve many operators' MCP servers, each under its own path.
PATH_HOSTED = frozenset({"smithery.ai"})
