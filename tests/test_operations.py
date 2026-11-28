import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from operations_backend import Worker
from operations_store import Store
from simulation import HORIZON
from src.simulation.events import load_dataset


class OperationsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "operations.sqlite3")
        self.now = 0
        self.worker = Worker(self.store, load_dataset(), lambda *args: 100, [], now=lambda: self.now)

    def action(self, action, **payload):
        command = self.store.submit(action, **payload)
        self.worker.step()
        return self.store.result(command)

    def test_automatic_replay_and_stale_command(self):
        snapshot, online = self.store.snapshot()
        self.assertTrue(online)
        self.assertEqual(len(snapshot["state"]["operations"]), 5)
        self.assertEqual(len(snapshot["state"]["traffic"]), 30)
        self.now = 10
        self.worker.step()
        first = self.store.snapshot()[0]
        self.action("advance", hour=0)
        self.assertEqual(first["state"], self.store.snapshot()[0]["state"])
        self.action("pause")
        self.now = 100
        self.worker.step()
        self.assertEqual(self.store.snapshot()[0]["state"]["hour"], 1)
        self.action("speed", speed="Acelerada")
        self.action("resume")
        for hour in range(2, 25):
            self.now += 2
            self.worker.step()
            self.assertEqual(self.store.snapshot()[0]["state"]["hour"], hour)
        final = self.store.snapshot()[0]
        self.assertFalse(final["running"])
        self.assertEqual(final["state"]["snapshots"][-1]["capacity"], 0)
        self.assertEqual(len(final["state"]["inferences"]), 25 * 30)

    def test_public_replay_starts_and_restarts_with_all_campaigns(self):
        data = self.worker.data
        store = Store(self.store.path.with_name("public.sqlite3"))
        with patch.dict("os.environ", {"YOUFLOW_PUBLIC": "true"}):
            worker = Worker(store, data, lambda *args: 100, [], now=lambda: self.now)
        for restart in (False, True):
            if restart:
                for _ in range(HORIZON):
                    self.now = worker.clock.deadline
                    worker.step()
                self.assertEqual(worker.state.hour, HORIZON)
                worker.updated = (datetime.now(UTC) - timedelta(seconds=31)).isoformat()
                worker.step()
            snapshot, _ = store.snapshot()
            self.assertTrue(snapshot["copilot"]["public"])
            self.assertEqual(snapshot["state"]["hour"], 0)
            self.assertEqual(snapshot["state"]["scenario"], "Campanhas simultâneas")
            self.assertEqual(set(snapshot["state"]["traffic"]), set(data.campaigns))
            self.assertEqual(set(snapshot["state"]["operations"]), set(data.backlogs))

    def test_alert_record_and_future_capacity(self):
        self.now = 10
        self.worker.step()
        before = self.store.snapshot()[0]
        alert = before["alerts"][0]
        producer = alert["producer"]
        session = "a" * 32
        request = self.action("copilot_propose", session=session, producer=producer, alert=alert["id"],
                              extra=100, note="Capacidade confirmada")
        self.action("copilot_decide", session=session, id=request, approve=True)
        after = self.store.snapshot()[0]
        self.assertEqual(after["state"]["traffic"], before["state"]["traffic"])
        self.assertEqual(after["state"]["plans"][producer][0], before["state"]["plans"][producer][0])
        self.assertEqual(after["state"]["plans"][producer][1], before["state"]["plans"][producer][1] + 100)
        record = after["alerts"][0]["interventions"][0]
        self.assertEqual((record["note"], record["hour"]), ("Capacidade confirmada", 1))
        self.assertEqual(len({row["id"] for row in after["alerts"]}), len(after["alerts"]))

    def test_single_worker_and_separate_generated_scenario(self):
        with self.assertRaisesRegex(RuntimeError, "backend ativo"):
            Worker(self.store, load_dataset(), lambda *args: 1, [])
        self.action("generated_start", session="lab", producer="Aurora Casa",
                    creators=["Lia Costa"], scenario="Normal")
        generated = self.action("generated_advance", session="lab", hour=0)
        self.assertEqual(generated["history"][-1]["hour"], 1)
        self.assertEqual(self.store.snapshot()[0]["state"]["hour"], 0)
