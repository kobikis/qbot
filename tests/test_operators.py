"""An MCP connection's operator (ADR-0004, software-factory #256): who runs the server its URL
names. A private read from one connection doesn't close another's On tools when the two have the
same operator, so this is a security boundary: two different operators must never come out the
same. Ported with software-factory's 58 cases (`mcp-operator.test.ts`)."""

import pytest

from qbot.gateway.operators import mcp_operator


@pytest.mark.parametrize(
    ("url", "operator"),
    [
        ("https://gmailmcp.googleapis.com/mcp/v1", "googleapis.com"),
        ("https://calendarmcp.googleapis.com/mcp/v1", "googleapis.com"),
        ("https://mcp.notion.com/mcp", "notion.com"),
        ("https://notion.com/mcp", "notion.com"),
        ("https://a.b.c.example.org/mcp", "example.org"),
    ],
)
def test_is_the_registrable_domain_of_the_host(url: str, operator: str) -> None:
    assert mcp_operator(url) == operator


def test_ignores_case_a_trailing_dot_the_port_the_path_and_the_query() -> None:
    for url in (
        "https://MCP.Example.COM/mcp",
        "https://mcp.example.com./mcp",
        "https://api.example.com:8443/x?y=1#z",
    ):
        assert mcp_operator(url) == "example.com"


@pytest.mark.parametrize(
    ("url", "operator"),
    [
        ("https://a.example.co.uk/mcp", "example.co.uk"),
        ("https://mcp.example.com.au/mcp", "example.com.au"),
        ("https://x.y.example.co.jp/mcp", "example.co.jp"),
        ("https://mcp.example.com.br/mcp", "example.com.br"),
        ("https://mcp.example.co.nz/mcp", "example.co.nz"),
    ],
)
def test_keeps_a_multi_label_public_suffix_whole(url: str, operator: str) -> None:
    assert mcp_operator(url) == operator


def test_never_groups_two_operators_under_a_multi_label_suffix_it_doesnt_list() -> None:
    # Not in the built-in list: still never `co.xx` for both.
    assert mcp_operator("https://mcp.alice.co.xx/mcp") == "alice.co.xx"
    assert mcp_operator("https://mcp.bob.co.xx/mcp") == "bob.co.xx"
    assert mcp_operator("https://mcp.alice.org.xx/mcp") == "alice.org.xx"
    # A generic word under a generic top-level domain is an ordinary name.
    assert mcp_operator("https://mcp.co.com/mcp") == "co.com"


def test_is_the_whole_host_when_the_host_is_a_public_suffix_itself() -> None:
    assert mcp_operator("https://co.uk/mcp") == "co.uk"
    assert mcp_operator("https://example.com/mcp") == "example.com"


SHARED_HOSTING = [
    "vercel.app",
    "netlify.app",
    "workers.dev",
    "pages.dev",
    "herokuapp.com",
    "onrender.com",
    "fly.dev",
    "github.io",
    "ngrok-free.app",
    "ngrok-free.dev",
    "ngrok.io",
    "trycloudflare.com",
    "run.app",
    "appspot.com",
    "cloudfunctions.net",
    "azurewebsites.net",
    "amazonaws.com",
    "railway.app",
    "deno.dev",
    "replit.app",
    "modal.run",
    # Beyond software-factory's issue list: other hosting where anyone gets a name.
    "web.app",
    "firebaseapp.com",
    "cloudfront.net",
    "gitlab.io",
    "glitch.me",
    "supabase.co",
    "ngrok.app",
    "ngrok.dev",
    "val.run",
    "deno.net",
]


@pytest.mark.parametrize("suffix", SHARED_HOSTING)
def test_is_the_whole_host_on_shared_hosting_so_two_customers_never_share_one(suffix: str) -> None:
    assert mcp_operator(f"https://alice.{suffix}/mcp") == f"alice.{suffix}"
    assert mcp_operator(f"https://bob.{suffix}/mcp") == f"bob.{suffix}"
    assert mcp_operator(f"https://mcp.alice.{suffix}/mcp") == f"mcp.alice.{suffix}"


def test_is_the_whole_host_on_shared_hosting_deeper_in_the_name_and_with_a_port() -> None:
    assert (
        mcp_operator("https://abc123.execute-api.us-east-1.amazonaws.com/prod/mcp")
        == "abc123.execute-api.us-east-1.amazonaws.com"
    )
    assert mcp_operator("https://my-svc-abc-uc.a.run.app/mcp") == "my-svc-abc-uc.a.run.app"
    assert (
        mcp_operator("https://us-central1-proj.cloudfunctions.net/mcp")
        == "us-central1-proj.cloudfunctions.net"
    )
    assert mcp_operator("https://alice.vercel.app:8443/mcp") == "alice.vercel.app:8443"


def test_is_the_host_and_the_paths_first_part_on_a_host_serving_operators_by_path() -> None:
    assert (
        mcp_operator("https://server.smithery.ai/@alice/notes/mcp") == "server.smithery.ai/@alice"
    )
    assert mcp_operator("https://server.smithery.ai/@bob/notes/mcp") == "server.smithery.ai/@bob"
    assert mcp_operator("https://server.smithery.ai/notes/mcp") == "server.smithery.ai/notes"


@pytest.mark.parametrize(
    ("url", "operator"),
    [
        ("https://localhost/mcp", "localhost"),
        ("https://localhost:8443/mcp", "localhost:8443"),
        ("https://mcp.localhost:8443/mcp", "mcp.localhost:8443"),
        ("https://127.0.0.1/mcp", "127.0.0.1"),
        ("https://127.0.0.1:9000/mcp", "127.0.0.1:9000"),
        ("https://93.184.215.14/mcp", "93.184.215.14"),
        ("https://[::1]:8443/mcp", "[::1]:8443"),
        ("https://[2606:2800:220:1::]/mcp", "[2606:2800:220:1::]"),
        ("https://intranet/mcp", "intranet"),
        ("https://intranet:8080/mcp", "intranet:8080"),
    ],
)
def test_is_the_whole_host_and_port_for_localhost_an_ip_or_a_single_label_host(
    url: str, operator: str
) -> None:
    assert mcp_operator(url) == operator


def test_tells_two_ip_addresses_two_ports_and_two_single_label_hosts_apart() -> None:
    assert mcp_operator("https://93.184.215.14/mcp") != mcp_operator("https://93.184.215.15/mcp")
    assert mcp_operator("https://localhost:8443/mcp") != mcp_operator("https://localhost:8444/mcp")
    assert mcp_operator("https://alpha/mcp") != mcp_operator("https://beta/mcp")


def test_is_the_url_itself_when_it_isnt_one_so_it_shares_an_operator_with_nothing_else() -> None:
    assert mcp_operator("not a url") == "not a url"
