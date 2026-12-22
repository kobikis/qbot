# syntax=docker/dockerfile:1
# The Browser's image (ADR-0007): `make browser-image` builds it from the repo root and labels it
# with the hash of what it holds (qbot.browser.container.browser_code_hash), so the app refuses a
# stale one.
#
# What goes in: Playwright's own image (Ubuntu, its Chromium and the libraries it needs), pinned
# by digest; Playwright's Python client, pinned by hash; and docker/browser/driver.py. Nothing of
# the app: no gateway, no secret store, no database code, no data, no env file, no key.
# docker/browser.Dockerfile.dockerignore keeps the rest of the repo out of the build. The app
# runs it locked down (qbot.browser.container): this non-root user, a read-only root, no
# capabilities, no new privileges, no mounts, no env, on an internal network whose only exit is
# the app's filtering proxy.

FROM mcr.microsoft.com/playwright/python:v1.66.1-noble@sha256:1d5f6a9023d01cfbde83df74ac04bd7993bdde2ca3533ae78d1d06db8a2bc9f2

COPY docker/browser/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --break-system-packages --require-hashes --no-deps \
    -r /app/requirements.txt \
  && rm -rf /root/.cache

# No setuid or setgid binaries: nothing in the container needs one, and the build fails if one is left.
RUN find / -xdev -perm /6000 -type f -exec chmod a-s {} + \
  && test -z "$(find / -xdev -perm /6000 -type f)"
RUN groupadd --gid 10002 browser \
  && useradd --uid 10002 --gid 10002 --no-create-home --home-dir /tmp --shell /usr/sbin/nologin browser

COPY docker/browser/driver.py /app/driver.py

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp

USER 10002:10002
WORKDIR /tmp
# The app gives the command itself, with the proxy's address (qbot.browser.container).
CMD ["python", "/app/driver.py"]
