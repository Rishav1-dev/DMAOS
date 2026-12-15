"""board_backup - the signed state backup: state.json is signed with a key only root can read, so a restore never
loads a hand-edited file.
MIT License (see LICENSE).
"""

import hashlib
import hmac
import json
import os
import secrets
import sys

core = None      # the running board module (board.py), set by board_v3.connect


def _key_path():
    return os.path.join(os.path.dirname(core.DB_PATH), "state.key")


def _key():
    p = _key_path()
    for _ in range(2):
        try:
            with open(p, "rb") as f:
                return f.read().strip()
        except OSError:
            pass
        os.makedirs(os.path.dirname(p), exist_ok=True)
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(secrets.token_hex(32).encode())
        except FileExistsError:
            pass
    raise RuntimeError("cannot create the signing key")


def _sign(body):
    return hmac.new(_key(), json.dumps(body, sort_keys=True, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


def check_state(data):
    """(ok, why). A backup is trusted only if its signature matches: a file in the project folder can be edited by
    anyone who can write there, the signing key lives next to the database where agents cannot."""
    sig = data.get("sig")
    if not sig:
        return False, "not signed"
    if not os.path.exists(_key_path()):
        return False, "no signing key on this machine"
    body = {k: v for k, v in data.items() if k != "sig"}
    if hmac.compare_digest(str(sig), _sign(body)):
        return True, ""
    return False, "the signature does not match: the file was changed"


def backup_path():
    # one trusted copy per database file (several databases may share a folder, as in the tests)
    return os.path.join(os.path.dirname(core.DB_PATH), "backup", os.path.basename(core.DB_PATH) + ".state.json")


def load_state(path):
    """Used by restore(): the trusted copy next to the database first, then the project copy; both must verify."""
    for p in (backup_path(), path):
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        ok, why = check_state(data)
        if ok:
            return data
        sys.stderr.write("board: not restoring from %s (%s). The owner can accept an unsigned file once with "
                         "BOARD_ACCEPT_UNSIGNED=1.\n" % (p, why))
        if os.environ.get("BOARD_ACCEPT_UNSIGNED") == "1" and why in ("not signed", "no signing key on this machine"):
            return data
    return None


def export_backup(con):
    p = backup_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    core.write_atomic(p, json.dumps(core.dump_state(con), indent=1))
