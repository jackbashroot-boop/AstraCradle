"""Small, non-sensitive summaries for library research operations."""
from __future__ import annotations

def research_status(result: object, *, single_topic: bool = False) -> tuple[str, bool]:
    """Return honest display text and whether it needs attention.

    Suppress raw errors, paths, URLs and topic text from untrusted exceptions.
    Counts are validated as nonnegative integers before display.
    """
    if not isinstance(result,dict):return 'Library research did not complete; no success was confirmed.',True
    def count(key):
        val=result.get(key,0)
        return val if type(val) is int and 0<=val<=1_000_000 else 0
    stored=count('stored_chunks' if single_topic else 'stored')
    failed=count('topics_failed')
    if result.get('ok') is True:
        return f'Library research finished: {stored} chunk(s) stored.',False
    if stored:
        suffix=f' {failed} topic(s) failed.' if failed else ''
        return f'Library research was incomplete: {stored} chunk(s) retained.{suffix}',True
    suffix=f' {failed} topic(s) failed.' if failed else ''
    return f'Library research did not complete; no chunks were reported stored.{suffix}',True
