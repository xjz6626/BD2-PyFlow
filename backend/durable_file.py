"""Bounded local-only handling of Windows atomic replacement sharing races."""
from pathlib import Path
import time


def replace_file(source, destination):
    """Retry ONLY the local rename, never a request or workflow action.

    Windows readers/virus scanners may briefly deny replace even after the
    writer has closed and fsynced its temporary file. A persistent error still
    propagates with both the prior file and temporary evidence preserved.
    """
    delays = (0, .02, .05, .1, .2, .4)
    for attempt, delay in enumerate(delays):
        if delay:time.sleep(delay)
        try:
            return Path(source).replace(destination)
        except PermissionError as exc:
            if getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == len(delays)-1:
                raise
