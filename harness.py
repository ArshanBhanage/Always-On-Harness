import argparse
import asyncio
import fcntl
import os
import sqlite3
import sys
import time
from pathlib import Path

from brain import ask_claude

SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox (
    id INTEGER PRIMARY KEY, source TEXT NOT NULL, text TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, available INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY, event INTEGER NOT NULL REFERENCES inbox(id), text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS proposals (
    id INTEGER PRIMARY KEY, event INTEGER NOT NULL REFERENCES inbox(id), kind TEXT NOT NULL,
    text TEXT NOT NULL, seconds INTEGER, status TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS memory (id INTEGER PRIMARY KEY, text TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS timers (id INTEGER PRIMARY KEY, due INTEGER NOT NULL, text TEXT NOT NULL);
"""


def connect(directory):
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "harness.db", timeout=10, isolation_level="IMMEDIATE")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    return db


def enqueue(db, source, text):
    if not text.strip() or len(text) > 8000:
        raise ValueError("Message must contain 1 to 8000 characters")
    return db.execute("INSERT INTO inbox(source,text) VALUES (?,?)", (source, text)).lastrowid


def emit(db, event, text):
    db.execute("INSERT INTO outbox(event,text) VALUES (?,?)", (event, text))


def decide(db, number, allow, now):
    with db:
        db.execute("BEGIN IMMEDIATE")
        item = db.execute("SELECT * FROM proposals WHERE id=? AND status='pending'", (number,)).fetchone()
        if item is None:
            raise ValueError("No pending request with that ID")
        status = "approved" if allow else "denied"
        if allow and item["kind"] == "remember":
            db.execute("INSERT OR IGNORE INTO memory(text) VALUES (?)", (item["text"],))
        if allow and item["kind"] == "remind":
            db.execute("INSERT INTO timers(due,text) VALUES (?,?)", (now + item["seconds"], item["text"]))
        db.execute("UPDATE proposals SET status=? WHERE id=?", (status, number))
        emit(db, item["event"], f"Request {number} {status}.")


def release_timers(db, now):
    with db:
        db.execute("BEGIN IMMEDIATE")
        for item in db.execute("SELECT * FROM timers WHERE due<=? ORDER BY due,id", (now,)).fetchall():
            enqueue(db, "timer", item["text"])
            db.execute("DELETE FROM timers WHERE id=?", (item["id"],))


def validate(action):
    if not isinstance(action, dict) or action.get("kind") not in ("reply", "remember", "remind"):
        raise ValueError("Unknown action")
    text = action.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 8000:
        raise ValueError("Invalid action text")
    if action["kind"] == "remind":
        seconds = action.get("seconds")
        if type(seconds) is not int or not 1 <= seconds <= 31536000:
            raise ValueError("Delay must be 1 to 31536000 seconds")


def command(text, memory):
    name, _, rest = text.partition(" ")
    if name == "/recall":
        return {"kind": "reply", "text": "\n".join(memory)[:8000] or "No saved notes."}
    if name == "/remember" and rest.strip():
        return {"kind": "remember", "text": rest}
    if name == "/remind":
        delay, _, message = rest.partition(" ")
        if delay.isascii() and delay.isdigit() and len(delay) <= 8 and 1 <= int(delay) <= 31536000 and message.strip():
            return {"kind": "remind", "seconds": int(delay), "text": message}
    return {"kind": "reply", "text": "Use /recall, /remember TEXT, or /remind SECONDS TEXT."}


async def step(db, ask=ask_claude, now=None):
    now = int(time.time()) if now is None else now
    release_timers(db, now)
    event = db.execute("SELECT * FROM inbox WHERE done=0 AND available<=? ORDER BY id LIMIT 1", (now,)).fetchone()
    if event is None:
        return False
    number, text = event["id"], event["text"]
    if event["source"] == "timer":
        with db:
            emit(db, number, f"Reminder: {text}")
            db.execute("UPDATE inbox SET done=1 WHERE id=?", (number,))
        return True

    memory = [row[0] for row in db.execute("SELECT text FROM memory ORDER BY id DESC LIMIT 32")]
    try:
        if text.startswith("/"):
            action = command(text, memory)
        else:
            history = db.execute("""
                SELECT inbox.text AS input, outbox.text AS output FROM outbox
                JOIN inbox ON inbox.id=outbox.event WHERE inbox.id < ?
                ORDER BY outbox.id DESC LIMIT 6
            """, (number,)).fetchall()
            action = await ask({"message": text, "memory": memory, "recent": [dict(row) for row in reversed(history)]})
        validate(action)
    except Exception as error:
        attempts = event["attempts"] + 1
        failed = attempts >= 3
        print(f"Event {number}, attempt {attempts}: {type(error).__name__}", file=sys.stderr, flush=True)
        with db:
            db.execute("UPDATE inbox SET attempts=?, available=?, done=? WHERE id=?",
                       (attempts, now + 5 * attempts, failed, number))
            if failed:
                emit(db, number, "Request failed after three attempts. Check worker credentials and logs, then resend.")
        return True

    with db:
        if action["kind"] == "reply":
            emit(db, number, action["text"])
        else:
            request = db.execute("INSERT INTO proposals(event,kind,text,seconds) VALUES (?,?,?,?)",
                                 (number, action["kind"], action["text"], action.get("seconds"))).lastrowid
            delay = f" after {action['seconds']}s" if action["kind"] == "remind" else ""
            emit(db, number, f"Request {request} awaiting approval: {action['kind']}{delay} — {action['text']}")
        db.execute("UPDATE inbox SET done=1 WHERE id=?", (number,))
    return True


async def serve(db, directory):
    with (directory / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("A worker is already running for this state directory") from None
        while True:
            if not await step(db):
                await asyncio.sleep(0.5)


def main():
    parser = argparse.ArgumentParser(description="Personal agent inbox and worker")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run")
    commands.add_parser("send").add_argument("text")
    commands.add_parser("outbox").add_argument("--after", type=int, default=0)
    commands.add_parser("pending")
    for name in ("approve", "deny"):
        commands.add_parser(name).add_argument("id", type=int)
    args = parser.parse_args()
    directory = Path(os.getenv("HARNESS_STATE", "state"))
    os.umask(0o077)
    db = connect(directory)
    try:
        if args.command == "run":
            asyncio.run(serve(db, directory))
        elif args.command == "send":
            with db:
                number = enqueue(db, "owner", args.text)
            print(f"Queued {number}")
        elif args.command == "outbox":
            for row in db.execute("SELECT * FROM outbox WHERE id>? ORDER BY id", (args.after,)):
                print(f"[{row['id']}] inbox {row['event']} | {row['text']}")
        elif args.command == "pending":
            for row in db.execute("SELECT * FROM proposals WHERE status='pending' ORDER BY id"):
                delay = f" after {row['seconds']}s" if row['kind'] == 'remind' else ""
                print(f"{row['id']} | {row['kind']}{delay} | {row['text']}")
        else:
            decide(db, args.id, args.command == "approve", int(time.time()))
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    except KeyboardInterrupt:
        pass
    finally:
        db.close()


if __name__ == "__main__":
    main()
