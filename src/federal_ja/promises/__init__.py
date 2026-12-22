"""Finds sole-source notices that go against what the agency wrote earlier about competing the same work.

EXPERIMENTAL. find.py (text rules) -> match.py (pairs an earlier document with a new notice) -> judge.py (several
Claude Haiku calls per new notice, quote checks in code, then a vote) -> cli.py. See docs/promises.md.
"""
