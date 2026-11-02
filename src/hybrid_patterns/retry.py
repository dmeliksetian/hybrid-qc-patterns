"""Bounded retries with exponential backoff."""

import time


def with_backoff(
    fn,
    *,
    attempts=3,
    base_delay=1.0,
    max_delay=30.0,
    retry_on=(ConnectionError, TimeoutError),
    sleep=time.sleep,
    on_retry=None,
):
    """Call ``fn()`` up to ``attempts`` times, sleeping base_delay * 2**n between tries.

    Only exceptions in ``retry_on`` are retried; anything else propagates at once. The
    last failure is re-raised. Wrap job *submission* only: retrying a call that may
    already have reached the QPU can pay for the same work twice.
    """
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    for n in range(attempts):
        try:
            return fn()
        except retry_on as exc:
            if n == attempts - 1:
                raise
            delay = min(base_delay * 2**n, max_delay)
            if on_retry is not None:
                on_retry(n + 1, exc, delay)
            sleep(delay)
