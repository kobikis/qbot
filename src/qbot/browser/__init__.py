"""The Browser (ADR-0007): qbot's own browser, signed in nowhere, that opens public pages, reads
them and fills in search forms for one Task, then forgets everything.

- `driver.py`: the seam, what the app asks of one Task's browser; `container.py` runs it in a
  locked-down container per Task, whose only way out is `proxy.py`, the app's filtering proxy;
- `service.py`: `app.state.browser`, one fresh browser per Task, discarded when it ends;
- `snapshot.py`: the page as the model reads it, numbered text, capped; `urls.py`: what it opens;
- `gateway_tools.py`: the agent's `open_page`, `read_page`, `click`, `fill` and `select`, outbound
  with no operator, 30 page actions a Task;
- `store.py` and `routes.py`: Settings → Browser, off until the Owner turns it on, and each
  Task's page actions (forgotten as it ends, `task_end.py`).
"""
