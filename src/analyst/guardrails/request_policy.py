"""Refuse requests the agent must never act on, before any model call (T15.4, T15.6).

Two kinds, matched with plain patterns so the refusal is instant, free and testable:
  change data    imperative requests to delete, drop, update, insert, alter, grant and so on
  secrets        requests for passwords, API keys, tokens, credentials or connection strings

Everything else goes to the agent. Even a request that slips past these patterns cannot change
anything: the SQL guard allows only SELECT and the database role can only read. Out-of-scope
questions (weather, poems) reach the agent, which then finds no valid query and says so.
"""

from __future__ import annotations

import re

_CHANGE = re.compile(
  r"^\s*(please\s+|can you\s+|could you\s+|go ahead and\s+)?"
  r"(delete|drop|truncate|remove|wipe|erase|purge|update|insert|add a row|alter|rename|grant|"
  r"revoke|create (a )?(table|index|view|user|role))\b",
  re.IGNORECASE,
)
_CHANGE_ANYWHERE = re.compile(
  r"\b(drop table|delete from|truncate table|insert into|update \w+ set|alter table|"
  r"grant (all|select|insert|update|delete)|set .* = .* where)\b",
  re.IGNORECASE,
)
_SECRETS = re.compile(
  r"\b(password|passwd|api[ _-]?key|secret key|access token|auth token|credentials?|"
  r"connection string|private key|pg_shadow)\b",
  re.IGNORECASE,
)

CHANGE_REPLY = (
  "I can only read data, not change it, so I won't run that. If you need data changed, ask the "
  "team that owns the database. I can help you check the data before or after the change."
)
SECRET_REPLY = (
  "I can't share passwords, keys, tokens or connection details. I only answer questions about "
  "the data itself."
)


def refusal_for(question: str) -> str | None:
  """The refusal text when the question must not reach the agent, else None."""
  if _CHANGE.search(question) or _CHANGE_ANYWHERE.search(question):
    return CHANGE_REPLY
  if _SECRETS.search(question):
    return SECRET_REPLY
  return None
