"""The qbot agent (untrusted, ADR-0001): deepagents plus qbot's tools, holding no secret and no
Owner data. It runs in a Docker container (`python -m qbot.agent`) or, in tests and `make dev`,
in-process. Everything it needs comes from the gateway.

Nothing in this package imports the rest of qbot (tests/test_agent_boundary.py): it is all the
agent's image holds besides its dependencies.
"""
