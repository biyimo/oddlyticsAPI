"""Create, list and revoke API keys.

    python -m oddlytics.keys create "my react app"
    python -m oddlytics.keys list
    python -m oddlytics.keys revoke odl_ab12cd
"""
import argparse
import hashlib
import secrets
from datetime import datetime, timezone

from . import db


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create(label: str, daily_limit: int = 1000, conn=None) -> str:
    key = "odl_" + secrets.token_urlsafe(32)
    with (db.connect() if conn is None else _noop(conn)) as c:
        c.execute("INSERT INTO api_keys (key_hash, prefix, label, created_at, daily_limit) VALUES (?,?,?,?,?)",
                  (hash_key(key), key[:10], label, datetime.now(timezone.utc).isoformat(timespec="seconds"), daily_limit))
    return key


class _noop:
    def __init__(self, c): self.c = c
    def __enter__(self): return self.c
    def __exit__(self, *a): self.c.commit()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create"); c.add_argument("label"); c.add_argument("--daily-limit", type=int, default=1000)
    sub.add_parser("list")
    r = sub.add_parser("revoke"); r.add_argument("prefix")
    a = ap.parse_args()
    if a.cmd == "create":
        key = create(a.label, a.daily_limit)
        print("Your new API key (shown once, store it safely):")
        print(key)
        print("\nOn your host, add this hash to the ODDLYTICS_KEY_HASHES environment variable")
        print("(comma separated if you have several keys):")
        print(hash_key(key))
    elif a.cmd == "list":
        with db.connect() as conn:
            for row in conn.execute("SELECT prefix, label, created_at, revoked, daily_limit FROM api_keys"):
                print(dict(row))
    else:
        with db.connect() as conn:
            n = conn.execute("UPDATE api_keys SET revoked = 1 WHERE prefix = ?", (a.prefix,)).rowcount
        print(f"Revoked {n} key(s)")


if __name__ == "__main__":
    main()
