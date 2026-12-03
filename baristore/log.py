"""One log for everything: timestamped lines in ~/.baristore/baristore.log
(its newest part only, see `trim`), the last lines in memory, and the
report `baristore log` and the page show."""

import collections
import os
import sys
import threading
import time

from . import state

KEEP = 400
MAX_FILE = 2 << 20          # a log file longer than this ...
TRIMMED = 512 << 10         # ... is cut to its last this many bytes

_lock = threading.Lock()
_recent = collections.deque(maxlen=KEEP)
_file = None
_written = 0


def trim(path):
    """Cuts a log that grew past MAX_FILE to its last lines: it is only
    ever appended to."""
    try:
        size = os.path.getsize(path)
        if size <= MAX_FILE:
            return
        with open(path, "rb") as f:
            f.seek(size - TRIMMED)
            tail = f.read()
    except OSError:
        return
    start = tail.find(b"\n") + 1
    try:
        state.write_private(path, tail[start:])
    except OSError:
        pass


def stamp():
    now = time.time()
    return time.strftime("%H:%M:%S", time.gmtime(now)) + ".%03dZ" % int(now % 1 * 1000)


def line(text):
    """One line, written whole (two threads' lines never run into each
    other)."""
    global _file, _written
    entry = "%s %s" % (stamp(), text)
    if os.environ.get("BARISTORE_ECHO"):
        print(entry, file=sys.stderr, flush=True)
    with _lock:
        path = state.path("baristore.log")
        if _written % 1000 == 0:
            if _file is not None:
                _file.close()
                _file = None
            trim(path)
        _written += 1
        try:
            if _file is None:
                os.makedirs(state.home(), exist_ok=True)
                _file = open(path, "a", encoding="utf-8")
            _file.write(entry + "\n")
            _file.flush()
        except OSError:
            _file = None
        _recent.append(entry)


def recent():
    with _lock:
        return list(_recent)


def report():
    """`baristore log` and Options › Log: the version and the log's last
    lines, to paste when something fails. Nothing is asked of the network."""
    from . import VERSION
    return "\n".join(["BariStore %s" % VERSION, "--- last log lines ---"]
                     + state.read_text("baristore.log").splitlines()[-200:])
