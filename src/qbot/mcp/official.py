"""The short list of official MCP servers the Add form offers, each checked against its vendor's
own docs on 2026-12-19. The Owner may paste any other address.

- Google Workspace (Gmail, Calendar, Drive):
  developers.google.com/workspace/guides/configure-mcp-servers.
  OAuth; Google offers no dynamic client registration, so the Owner makes an OAuth client in
  Google Cloud ("Personal mode onboarding" for their own account) and pastes its ID and secret.
- Slack: docs.slack.dev/ai/slack-mcp-server. Streamable HTTP, OAuth with the Owner's Slack app's
  client ID and secret (no dynamic registration).
- Notion: developers.notion.com/guides/mcp/get-started-with-mcp. OAuth; a bearer token on
  Business and Enterprise plans.
- Linear: linear.app/docs/mcp. OAuth 2.1 with dynamic client registration, or an API key as
  `Authorization: Bearer`.
- Atlassian (Rovo): support.atlassian.com/atlassian-rovo-mcp-server. `/v1/mcp/authv2` is the
  endpoint Atlassian recommends for OAuth clients.
- GitHub: docs.github.com (set up the GitHub MCP server). OAuth, or a personal access token as
  `Authorization: Bearer`.
"""

from typing import Literal

from pydantic import BaseModel

type SignIn = Literal["none", "header-token", "oauth"]


class OfficialServer(BaseModel):
    id: str
    name: str
    vendor: str
    url: str
    signIn: SignIn
    # What the Owner needs before Connect, in a sentence or two.
    note: str


_GOOGLE_CLIENT = (
    "Google registers no clients by itself: make an OAuth client in Google Cloud (Personal mode "
    "onboarding works for your own account), enable this server's API, and paste the client ID "
    "and secret."
)

OFFICIAL_SERVERS: list[OfficialServer] = [
    OfficialServer(
        id="gmail",
        name="gmail",
        vendor="Gmail (Google)",
        url="https://gmailmcp.googleapis.com/mcp/v1",
        signIn="oauth",
        note=_GOOGLE_CLIENT,
    ),
    OfficialServer(
        id="google-calendar",
        name="calendar",
        vendor="Google Calendar",
        url="https://calendarmcp.googleapis.com/mcp/v1",
        signIn="oauth",
        note=_GOOGLE_CLIENT,
    ),
    OfficialServer(
        id="google-drive",
        name="drive",
        vendor="Google Drive",
        url="https://drivemcp.googleapis.com/mcp/v1",
        signIn="oauth",
        note=_GOOGLE_CLIENT,
    ),
    OfficialServer(
        id="slack",
        name="slack",
        vendor="Slack",
        url="https://mcp.slack.com/mcp",
        signIn="oauth",
        note=(
            "Slack registers no clients by itself: paste the client ID and secret of your Slack "
            "app, with this page's redirect URL added to it."
        ),
    ),
    OfficialServer(
        id="notion",
        name="notion",
        vendor="Notion",
        url="https://mcp.notion.com/mcp",
        signIn="oauth",
        note="Signs in with OAuth. On Business and Enterprise plans a bearer token works too.",
    ),
    OfficialServer(
        id="linear",
        name="linear",
        vendor="Linear",
        url="https://mcp.linear.app/mcp",
        signIn="oauth",
        note="Signs in with OAuth, or paste a Linear API key as a header token.",
    ),
    OfficialServer(
        id="atlassian",
        name="atlassian",
        vendor="Atlassian (Jira, Confluence)",
        url="https://mcp.atlassian.com/v1/mcp/authv2",
        signIn="oauth",
        note="Signs in with OAuth, as Atlassian recommends for this address.",
    ),
    OfficialServer(
        id="github",
        name="github",
        vendor="GitHub",
        url="https://api.githubcopilot.com/mcp/",
        signIn="header-token",
        note=(
            "Paste a fine-grained personal access token for the repos you pick; it goes as "
            "Authorization: Bearer."
        ),
    ),
]
