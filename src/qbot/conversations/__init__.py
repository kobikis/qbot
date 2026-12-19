"""Conversations: Tasks that follow on from each other (GLOSSARY). A Conversation's id is the
agent's deepagents thread, saved through the gateway, so each Task sees the earlier turns, and
deepagents summarises a long one. A message sent while a Task of it works is queued, and the
queue runs in order (`qbot.tasks.service`)."""
