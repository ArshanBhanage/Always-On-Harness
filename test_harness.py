import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from harness import connect, decide, enqueue, step


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.db = self.open_db()

    def open_db(self):
        db = connect(self.directory)
        self.addCleanup(db.close)
        return db

    def send(self, text):
        with self.db:
            enqueue(self.db, "owner", text)

    def messages(self):
        return [row[0] for row in self.db.execute("SELECT text FROM outbox ORDER BY id")]

    async def test_approved_memory_reaches_next_sdk_call_after_restart(self):
        self.send("Remember my preferred editor.")
        ask = AsyncMock(return_value={"kind": "remember", "text": "Editor: Vim"})
        await step(self.db, ask)
        self.assertFalse(self.db.execute("SELECT * FROM memory").fetchall())
        decide(self.db, 1, True, 0)
        self.db.close()
        self.db = self.open_db()
        self.send("Which editor?")
        ask.return_value = {"kind": "reply", "text": "Vim"}
        await step(self.db, ask)
        context = ask.await_args.args[0]
        self.assertEqual(context["memory"], ["Editor: Vim"])
        self.assertEqual(context["recent"][-1]["output"], "Request 1 approved.")
        self.assertEqual(self.messages()[-1], "Vim")

    async def test_overdue_timer_fires_once_after_restart(self):
        self.send("/remind 5 Take bread out of oven")
        await step(self.db, now=10)
        decide(self.db, 1, True, 12)
        with self.assertRaises(ValueError):
            decide(self.db, 1, True, 13)
        self.assertFalse(await step(self.db, now=16))
        self.db.close()
        self.db = self.open_db()
        self.assertTrue(await step(self.db, now=50))
        self.assertFalse(await step(self.db, now=51))
        self.assertEqual(self.messages().count("Reminder: Take bread out of oven"), 1)

    async def test_denial_blocks_write(self):
        self.send("/remember The door is blue")
        await step(self.db)
        decide(self.db, 1, False, 0)
        with self.assertRaises(ValueError):
            decide(self.db, 1, True, 1)
        self.send("/recall")
        await step(self.db)
        self.assertEqual(self.messages()[-1], "No saved notes.")

    async def test_malformed_model_output_retries_without_blocking_inbox(self):
        ask = AsyncMock(return_value={"kind": "remind", "text": "x", "seconds": True})
        self.send("Set a reminder")
        self.send("/recall")
        for now in (0, 1, 5, 15):
            self.assertTrue(await step(self.db, ask, now))
        self.assertFalse(await step(self.db, ask, 100))
        self.assertEqual(ask.await_count, 3)
        self.assertEqual(self.messages()[0], "No saved notes.")
        self.assertIn("failed after three attempts", self.messages()[-1])
        self.assertEqual(self.db.execute("SELECT count(*) FROM proposals").fetchone()[0], 0)
