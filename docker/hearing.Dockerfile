# syntax=docker/dockerfile:1
# The image that opens the Owner's recordings (qbot#96): `make hearing-image` builds it from the
# repo root and labels it with the hash of what it holds (qbot.hearing.container.hearing_code_hash),
# so the app refuses a stale one.
#
# What goes in: Python, pinned by digest; PyAV (FFmpeg's libraries), pinned by hash; and
# docker/hearing/unpack.py. Nothing of the app, no data, no key. The app runs it locked down
# (qbot.hearing.container): this non-root user, a read-only root, no capabilities, no new
# privileges, no mounts, no env and no network at all.

FROM python:3.14.6-slim-trixie@sha256:7bec7ddcddeff7975d6ba9b4be7dd6f6b2f55e7491539145e2978f7f97ce9144

COPY docker/hearing/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --require-hashes --no-deps --only-binary :all: -r /app/requirements.txt

# No setuid or setgid binaries: nothing in the container needs one, and the build fails if one is left.
RUN find / -xdev -perm /6000 -type f -exec chmod a-s {} + \
  && test -z "$(find / -xdev -perm /6000 -type f)"
RUN groupadd --gid 10003 hearing \
  && useradd --uid 10003 --gid 10003 --no-create-home --home-dir /tmp --shell /usr/sbin/nologin hearing

COPY docker/hearing/unpack.py /app/unpack.py

ENV PYTHONDONTWRITEBYTECODE=1 HOME=/tmp

USER 10003:10003
WORKDIR /tmp
# The app gives the command itself, with the longest a recording may be (qbot.hearing.container).
CMD ["python", "/app/unpack.py", "300"]
