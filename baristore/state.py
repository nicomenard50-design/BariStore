"""Where BariStore keeps its files, its settings, and how secrets are written.

a-Shell's $HOME is the app's container and cannot be written; its Documents
folder can (the terminal starts there). Everything lives in
~/Documents/.baristore, which the Files app does not show; what the user
should see (exports) goes to ~/Documents/BariStore."""

import json
import os
import threading


def home():
    """`$BARISTORE_HOME`, else ~/Documents/.baristore (a-Shell), else
    ~/.baristore."""
    if os.environ.get("BARISTORE_HOME"):
        return os.environ["BARISTORE_HOME"]
    base = os.path.expanduser("~")
    docs = os.path.join(base, "Documents")
    return os.path.join(docs if os.path.isdir(docs) else base, ".baristore")


def path(name):
    return os.path.join(home(), name)


def exports():
    """A folder the Files app shows (On My iPhone › a-Shell › BariStore):
    what the user saves when the page cannot hand a file over."""
    d = os.path.join(os.path.dirname(home()), "BariStore")
    os.makedirs(d, exist_ok=True)
    return d


def remove_tree(path):
    """Deletes a folder and everything in it, one name at a time. Not
    shutil.rmtree: Clear cache, which used it, never answered in a-Shell and
    the whole store stopped (owner, 1.2.4-alpha.1); its dir_fd calls (openat,
    unlinkat, fdopendir) are what nothing else in BariStore does."""
    for root, dirs, files in os.walk(path, topdown=False):
        for name in files + dirs:
            p = os.path.join(root, name)
            try:
                if name in dirs and not os.path.islink(p):
                    os.rmdir(p)
                else:
                    os.remove(p)
            except OSError:
                pass
    try:
        os.rmdir(path)
    except OSError:
        pass


def write_private(target, data):
    """Writes `data` whole or not at all (pairing records, sessions, keys):
    to a file beside it, then in its place, readable by this user only."""
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    tmp = target + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data if isinstance(data, (bytes, bytearray)) else data.encode())
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, target)


def read_text(name, default=""):
    try:
        with open(path(name), encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return default


# What settings.json may hold, with the defaults: the page's theme, the
# install defaults, whether setup is done, the anisette server chosen in
# Options ("" = automatic) and the anisette servers the user added.
DEFAULTS = {"theme": "system", "oled": False, "increased_memory": False, "remove_extensions": False,
            "setup_done": False, "anisette": "", "anisette_servers": []}

_settings_lock = threading.Lock()


def _merge(into, patch):
    """Known keys of `patch` with the same type replace the saved ones."""
    if isinstance(patch, dict):
        for k, v in patch.items():
            if k in into and type(into[k]) is type(v):
                into[k] = v


def settings():
    s = json.loads(json.dumps(DEFAULTS))
    try:
        with open(path("settings.json"), "rb") as f:
            _merge(s, json.load(f))
    except (OSError, ValueError):
        pass
    return s


def save_settings(patch):
    with _settings_lock:
        s = settings()
        _merge(s, patch)
        write_private(path("settings.json"), json.dumps(s))
