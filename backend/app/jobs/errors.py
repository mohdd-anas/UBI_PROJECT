"""Failure classification for pipeline stages.

TransientError  -> retried with backoff, up to job_max_attempts in total.
PermanentError  -> FAILED immediately; retrying the same bytes cannot succeed.
Any other exception is treated as transient (bounded) and reported as INTERNAL_ERROR.
"""


class StageError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class TransientError(StageError):
    pass


class PermanentError(StageError):
    pass


class LeaseLost(Exception):
    """This worker no longer owns the job (lease expired and another worker reclaimed it)."""


# Error codes that describe the file itself: a manual retry is refused for these.
NON_RETRYABLE_CODES = frozenset(
    {"UNREADABLE_FILE", "ENCRYPTED_PDF", "EMPTY_DOCUMENT", "TOO_MANY_PAGES", "IMAGE_TOO_LARGE"}
)
