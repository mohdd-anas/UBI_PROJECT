"""Fault injection for demonstrating and testing recovery (disabled unless
ENABLE_FAULT_INJECTION=true).

Spec format: "<stage>:<transient|permanent>:<attempts>"
  index:transient:1  -> the index stage fails transiently on attempt 1 only; the
                        automatic retry (attempt 2) succeeds.
  index:transient:3  -> fails on attempts 1..3, exhausting retries -> FAILED (INDEXING);
                        a manual retry clears the fault ("the outage is over") and succeeds.
"""

import re

from app.jobs.errors import PermanentError, TransientError

SPEC_RE = re.compile(r"^(?P<stage>[a-z_]+):(?P<kind>transient|permanent):(?P<n>[1-9][0-9]?)$")


def validate_spec(spec: str, stage_names: list[str]) -> str:
    m = SPEC_RE.match(spec)
    if not m or m["stage"] not in stage_names:
        raise ValueError(f"fault spec must look like '<stage>:transient|permanent:<n>' with stage in {stage_names}")
    return spec


def maybe_inject(spec: str | None, stage: str, attempt: int) -> None:
    if not spec:
        return
    m = SPEC_RE.match(spec)
    if not m or m["stage"] != stage or attempt > int(m["n"]):
        return
    msg = f"simulated {m['kind']} failure in stage '{stage}' (attempt {attempt})"
    if m["kind"] == "transient":
        raise TransientError("SIMULATED_TRANSIENT", msg)
    raise PermanentError("SIMULATED_PERMANENT", msg)
