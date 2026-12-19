"""GitHub for qbot (qbot#17): read-only, through the gateway, with the Owner's own tokens.

- `allow_list`: the only GitHub reads qbot makes, each a GET path pattern.
- `client`: GitHub's REST API (GETs only, no redirects); `service.GitHub`: the app's GitHub,
  reading the tokens from the Keychain for each read (`app.state.github`).
- `reads`: search, an issue or pull request, a file or folder, CI, notifications, as plain data.
- `gateway_tools`: `github_search`, `github_read`, `github_file`, `github_ci` and
  `github_notifications`: private reads of external content, outbound to github.com.
- `token_check`, `words`, `connection`, `routes`: Settings → GitHub.
"""
