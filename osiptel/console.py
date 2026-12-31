"""Keep a console Ctrl+C away from the browser processes.

On Windows, Ctrl+C reaches every process of the console, which would kill the
browser driver and the queries that are meant to finish. Children created while
Ctrl+C is ignored inherit that setting; this process turns it back on at once.
"""

import sys
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def children_ignore_ctrl_c() -> Iterator[None]:
    if sys.platform != "win32":
        yield
        return
    import ctypes

    ctypes.windll.kernel32.SetConsoleCtrlHandler(None, True)
    try:
        yield
    finally:
        ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
