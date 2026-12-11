"""Durable per-session sequence allocation shared by clients and processes."""
import hashlib
from pathlib import Path
import sqlite3
import time
from contextlib import closing

DEFAULT_STORE = Path(__file__).resolve().parents[1] / 'local-validation/request-sequences.sqlite3'


def next_sequence(user_key, cookie, floor, store=DEFAULT_STORE):
    # Store a session fingerprint only, never the cookie or dynamic key.
    session = hashlib.sha256((user_key + '\0' + cookie).encode('utf-8')).hexdigest()
    store = Path(store)
    store.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(store), timeout=10)) as connection:
        with connection:
            connection.execute('CREATE TABLE IF NOT EXISTS sequences (session TEXT PRIMARY KEY, value INTEGER NOT NULL)')
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute('SELECT value FROM sequences WHERE session = ?', (session,)).fetchone()
            value = max(int(time.time()), floor + 1, row[0] + 1 if row else 0)
            connection.execute('INSERT OR REPLACE INTO sequences VALUES (?, ?)', (session, value))
    return value
