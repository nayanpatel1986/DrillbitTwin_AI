"""Manager (safety) PIN verification with per-user lockout.

Used by /auth/verify-pin and by the Modbus write endpoints. The PIN is short, so every check is
rate limited: after MAX_FAILURES wrong attempts within WINDOW_SECONDS the user is locked out until
the oldest failure leaves the window. State is in memory, which is enough for the single-process
offline install; a restart clears it.
"""
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Optional

from fastapi import HTTPException, status

MAX_FAILURES = int(os.getenv("PIN_MAX_FAILURES", "5"))
WINDOW_SECONDS = int(os.getenv("PIN_LOCKOUT_SECONDS", "900"))

_failures: Dict[str, Deque[float]] = defaultdict(deque)
_lock = threading.Lock()


def _prune(attempts: Deque[float], now: float) -> None:
    while attempts and now - attempts[0] >= WINDOW_SECONDS:
        attempts.popleft()


def reset_pin_failures() -> None:
    """Clear all lockout state (tests and admin tooling)."""
    with _lock:
        _failures.clear()


def check_manager_pin(pin: Optional[str], subject: str) -> None:
    """Raise HTTPException unless `pin` matches MANAGER_PIN.

    `subject` identifies who is attempting (normally the username) for lockout accounting.
    """
    manager_pin = os.getenv("MANAGER_PIN", "").strip()
    if not manager_pin:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="MANAGER_PIN is not configured on this installation")

    now = time.time()
    with _lock:
        attempts = _failures[subject]
        _prune(attempts, now)
        if len(attempts) >= MAX_FAILURES:
            retry_after = int(WINDOW_SECONDS - (now - attempts[0])) + 1
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                                detail="Too many wrong PIN attempts. Try again later.",
                                headers={"Retry-After": str(retry_after)})

        supplied = (pin or "").strip()
        if not supplied:
            # A missing PIN is not a guess, so it does not count towards the lockout.
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Safety PIN required")
        if secrets.compare_digest(supplied.encode(), manager_pin.encode()):
            attempts.clear()
            return
        attempts.append(now)

    # 403, not 401: the frontend treats any 401 as an expired session and logs the user out.
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid Manager PIN")
