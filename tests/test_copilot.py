import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import Mock, patch

import httpx
from groq import APITimeoutError

from copilot import Copilot, compact_context, execute_tool, validate
from copilot_store import clean_evidence_text, dashboard, enqueue, reserve
from forecasting import MODEL_DIR, load_optimized
from groq_client import Groq, GroqError, scrub
from operations_backend import Worker
from operations_store import Store
from src.simulation.events import load_dataset
from src.simulation.scenarios import SCENARIOS

SESSION = "a" * 32
OTHER = "b" * 32
RESPONSE = {"resumo": "Revise a capacidade.", "diagnostico": "Há risco projetado.",
            "plano": ["Confirme as vagas."], "prioridades": ["Revise a fila."],
            "mensagem": "Olá, confirme a expedição.", "limitacoes": ["Estoque indisponível."]}


def answer(content, **fields):
    return {"choices": [{"message": {"content": content, **fields}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


class CopilotTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "test.sqlite3")
        self.client = Mock(enabled=True, model="openai/gpt-oss-20b")
        self.worker = Worker(self.store, load_dataset(), lambda *args: 100, [], now=lambda: 0)
        self.context = compact_context(self.worker.payload(), self.worker.run_id)
        self.now = 1000.
        self.service = Copilot(self.store, self.client, wait=self.wait)

    def wait(self, seconds):
        self.now += seconds

    def job(self, kind="chat", question="Quais produtores precisam de atenção?"):
        sender = "auto" if kind == "alert" else SESSION
        target = self.context["alerts"][0]["id"] if kind == "alert" else ""
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return enqueue(db, sender, kind, target, question, self.context)

    def command(self, action, session=SESSION, **payload):
        job = self.store.submit(f"copilot_{action}", session=session, **payload)
        self.worker.step()
        return self.store.result(job)

    def test_tools_json_dedup_tokens_and_session_visibility(self):
        first = self.job()
        self.assertEqual(self.job(), first)
        tool = {"function": {"name": "get_campaign_metrics", "arguments": '{"campaign":"CA01"}'}}
        self.client.complete.side_effect = [answer(None, tool_calls=[tool]), answer(json.dumps(RESPONSE))]
        with patch("copilot.time.time", lambda: self.now):
            self.assertTrue(self.service.step())
            self.assertFalse(self.service.step())
        jobs, _, calls = dashboard(self.store, SESSION)
        self.assertEqual(calls, 2)
        self.assertEqual(jobs[0]["answer"]["evidence"]["get_campaign_metrics_4"]["id"], "CA01")
        self.assertEqual(dashboard(self.store, OTHER)[0], [])
        with self.store.connection() as db:
            rows = db.execute("SELECT * FROM copilot_usage ORDER BY id").fetchall()
        self.assertEqual(rows[1]["input_tokens"], 10)
        self.assertGreaterEqual(rows[1]["created"] - rows[0]["created"], 10)

    def test_schema_credentials_and_unknown_tools(self):
        fake_key = "gsk_" + "a" * 24
        self.assertNotIn(fake_key, scrub(fake_key))
        with self.assertRaises(ValueError):
            validate('{"resumo":9}')
        cleaned = validate(json.dumps({**RESPONSE, "resumo": f"Use {fake_key} para 999 pedidos."}))
        self.assertNotIn(fake_key, cleaned["resumo"])
        self.assertNotIn("999", cleaned["resumo"])
        self.assertEqual(clean_evidence_text("Risco alto. Alerta ALT-[ver evidências]."), "Risco alto.")
        self.assertEqual(
            clean_evidence_text("Revise ALT-0014. Ignore ALT-9999. Há 42 pedidos.", {"ALT-0014"}),
            "Revise ALT-0014.",
        )
        with self.assertRaises(ValueError):
            execute_tool("shell", {}, self.context)
        with self.assertRaises(ValueError):
            execute_tool("simulate_capacity", {"producer": "P01", "extra": True}, self.context)

    def test_simulation_only_changes_capacity_after_explicit_approval(self):
        current = self.worker.state
        result = self.command("simulate", producer="P01", extra=100)
        self.assertGreater(result["capacity_after"], result["capacity_before"])
        self.assertIs(current, self.worker.state)
        proposed = self.command("propose", producer="P01", extra=100, note="Aumento confirmado")
        self.assertEqual(proposed, self.command("propose", producer="P01", extra=100, note="Aumento confirmado"))
        self.assertIs(current, self.worker.state)
        with self.assertRaises(ValueError):
            self.command("decide", OTHER, id=proposed, approve=True)
        self.command("decide", id=proposed, approve=True)
        self.assertGreater(self.worker.state.plans["P01"][0], current.plans["P01"][0])
        with self.assertRaises(ValueError):
            self.command("decide", id=proposed, approve=True)
        rejected = self.command("propose", producer="P01", extra=4, note="Sugestão alternativa")
        self.command("decide", id=rejected, approve=False)
        self.assertEqual(dashboard(self.store, SESSION)[1][0]["status"], "Rejeitada")

    def test_disabled_timeout_and_rate_limit(self):
        with patch.dict("os.environ", {}, clear=True):
            client = Groq()
            self.assertFalse(client.enabled)
            with self.assertRaises(GroqError):
                client.complete([])
        with patch.dict("os.environ", {"GROQ_API_KEY": "local-test", "GROQ_ENABLED": "true"}), patch(
            "groq_client.GroqSDK"
        ) as sdk:
            client = Groq()
            create = sdk.return_value.chat.completions.create
            create.side_effect = APITimeoutError(httpx.Request("POST", "https://api.groq.com"))
            with self.assertRaisesRegex(GroqError, "Tempo limite"):
                client.complete([])
            self.assertEqual(sdk.call_args.kwargs["timeout"], 15)
            self.assertEqual(sdk.call_args.kwargs["max_retries"], 0)
            self.assertEqual(create.call_args.kwargs["max_completion_tokens"], 2048)
            self.assertEqual(create.call_args.kwargs["temperature"], .7)
        self.job("summary")
        self.client.complete.side_effect = GroqError("Groq HTTP 429", True, retry_after=120)
        with patch("copilot.time.time", lambda: self.now):
            self.service.step()
            next_job = self.job("summary", "Resumo posterior.")
            self.assertFalse(self.service.step())
            self.assertEqual(self.service.cooldown, self.now + 120)
        jobs, _, calls = dashboard(self.store, SESSION)
        self.assertEqual(calls, 1)
        self.assertEqual(jobs[0]["id"], next_job)
        self.assertEqual(jobs[0]["status"], "Pendente")
        self.assertEqual(jobs[1]["status"], "Indisponível")
        self.assertEqual(self.client.complete.call_count, 1)

    def test_global_and_session_budget(self):
        for tick in range(20):
            with self.store.connection() as db:
                self.assertIsNotNone(reserve(db, SESSION, 1, 30, now=1000 + tick * 11))
        with self.store.connection() as db:
            self.assertIsNone(reserve(db, SESSION, 1, 30, now=1300))
        with self.store.connection() as db:
            self.assertIsNone(reserve(db, "auto", 1, 20, now=1300))

    def test_retry_is_explicit_and_deduplicated(self):
        question = "Resuma a operação."
        source = self.job("summary", question)
        self.worker.ai = self.client
        with self.store.connection() as db:
            db.execute("UPDATE copilot_jobs SET status='Indisponível',error='Groq HTTP 429' WHERE id=?", (source,))
        retry = self.command("analyze", kind="summary", target="", question=question, retry=source)
        self.assertNotEqual(source, retry)
        self.assertEqual(retry, self.command("analyze", kind="summary", target="", question=question, retry=source))
        with self.assertRaises(ValueError):
            self.command("analyze", OTHER, kind="summary", target="", question=question, retry=source)
        self.client.complete.assert_not_called()

    def test_automatic_job_does_not_block_backend(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = Store(Path(temp.name) / "async.sqlite3")
        now = [0]
        worker = Worker(store, load_dataset(), lambda *args: 100, [], now=lambda: now[0], ai=self.client)
        pending = dashboard(store, SESSION)[0]
        self.assertTrue(pending)
        worker.step()
        self.assertEqual(len(dashboard(store, SESSION)[0]), len(pending))
        entered, released = Event(), Event()

        def slow_call(*args, **kwargs):
            entered.set()
            released.wait(3)
            raise GroqError("Groq HTTP 403")

        self.client.complete.side_effect = slow_call
        thread = Thread(target=Copilot(store, self.client).step, daemon=True)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            now[0] = 11
            worker.step()
            self.assertEqual(store.snapshot()[0]["state"]["hour"], 1)
            self.assertFalse(released.is_set())
        finally:
            released.set()
            thread.join(4)
        self.assertTrue(any(row["status"] == "Indisponível" for row in dashboard(store, SESSION)[0]))

    def test_public_mode_rejects_shared_mutations(self):
        self.worker.public = True
        with self.assertRaisesRegex(ValueError, "operação privada"):
            self.command("propose", producer="P01", extra=5, note="Capacidade isolada")
        command = self.store.submit("pause")
        self.worker.step()
        with self.assertRaisesRegex(ValueError, "modo público"):
            self.store.result(command)

    @unittest.skipUnless((MODEL_DIR / "selected.joblib").exists(), "artefato ausente")
    def test_demo_operational_trajectory(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        forecast, metrics = load_optimized()
        worker = Worker(Store(Path(temp.name) / "demo.sqlite3"), load_dataset(), forecast, metrics, now=lambda: 0)
        worker.start(SCENARIOS[-1], None, None)
        point = next(point for point in worker.state.snapshots if point.producer == "P01")
        self.assertEqual(point.risk, "Normal")
        for _ in range(18):
            worker.advance()
            point = next(point for point in reversed(worker.state.snapshots) if point.producer == "P01")
            if point.risk in {"Alto", "Crítico"}:
                break
        self.assertGreater(point.traffic.clicks, 0)
        self.assertGreater(point.traffic.sales, 0)
        self.assertIn(point.risk, {"Alto", "Crítico"})
        worker.human_action("intervene", {"producer": "P01", "extra": 100, "note": "Teste de capacidade"})
        self.assertEqual(next(point for point in reversed(worker.state.snapshots) if point.producer == "P01").risk, "Normal")
