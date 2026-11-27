import os
import time
import unittest
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from copilot_store import enqueue
from forecasting import MODEL_DIR, load_optimized
from model import evaluate_selection, predict, train
from operations_backend import Worker
from operations_store import Store
from src.simulation.events import load_dataset


class InterfaceTests(unittest.TestCase):
    def test_all_pages_with_live_backend(self):
        optimized = (MODEL_DIR / "selected.joblib").exists()
        if optimized:
            forecast, metrics = load_optimized()
        else:
            models, _ = train()
            forecast, metrics = partial(predict, models), evaluate_selection()
        with TemporaryDirectory() as temp:
            database = Path(temp) / "operations.sqlite3"
            worker = Worker(Store(database), load_dataset(), forecast, metrics)
            with worker.store.connection() as db:
                first = enqueue(db, "auto", "alert", "ALT-TEST", "Diagnóstico de teste.", {}, key="first")
                enqueue(db, "auto", "alert", "ALT-TEST", "Diagnóstico de teste.", {}, key="second")
                db.execute("UPDATE copilot_jobs SET status='Indisponível',error='Groq HTTP 429' WHERE id=?", (first,))
            stopped = Event()

            def run_backend():
                while not stopped.is_set():
                    worker.step()
                    time.sleep(.03)

            thread = Thread(target=run_backend, daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ, {"YOUFLOW_DB": str(database)}):
                    app = AppTest.from_file("app.py", default_timeout=30).run()
                    self.assertFalse(app.exception)
                    self.assertEqual(next(metric.value for metric in app.metric
                                          if metric.label == "Produtores monitorados"), "5")
                    self.assertFalse(any(button.label == "Pausar" for button in app.button))
                    self.assertFalse(any(button.label == "Desempenho da IA" for button in app.sidebar.button))
                    if optimized:
                        self.assertIsNotNone(worker.store.snapshot()[0]["state"]["snapshots"][0]["p90"])
                    for name in ("Creators", "Produtores", "Campanhas", "Previsões", "Alertas operacionais", "YouFlow Copilot",
                                 "Análise manual", "Simulador de campanhas"):
                        app.sidebar.button(key=f"nav_{name}").click().run()
                        self.assertFalse(app.exception, (name, [error.message for error in app.exception]))
                        self.assertTrue(app.title[0].value.endswith(
                            "Central de Incidentes Operacionais" if name == "Alertas operacionais" else name))
                        if name == "Alertas operacionais":
                            app.radio(key="incident_scope").set_value("Todos").run()
                            self.assertFalse(app.exception)
                            cards = [button for button in app.button if (button.key or "").startswith("incident_open_")]
                            if cards:
                                cards[-1].click().run()
                                selected = app.session_state["incident_selected"]
                                app.run()
                                self.assertEqual(app.session_state["incident_selected"], selected)
                                self.assertEqual(app.radio(key="incident_scope").value, "Todos")
                                self.assertFalse(app.exception)
                        if name == "YouFlow Copilot":
                            self.assertTrue(any(widget.label == "Análises realizadas" for widget in app.metric))
                            self.assertEqual(len([button for button in app.button if button.key == "copilot_open_ALT-TEST"]), 1)
                            self.assertEqual(len(app.selectbox(key="copilot_version_ALT-TEST").options), 2)
                            next(button for button in app.button if button.label == "Nova conversa").click().run()
                            scope = app.session_state["copilot_thread"]
                            app.run()
                            self.assertTrue(scope.startswith("chat-"))
                            self.assertEqual(app.session_state["copilot_thread"], scope)
                            self.assertFalse(app.exception)
                        if name != "Análise manual":
                            self.assertFalse(any(widget.label == "Horas decorridas" for widget in app.select_slider))
                        if name == "Simulador de campanhas":
                            next(button for button in app.button if button.label == "Pausar").click().run()
                            self.assertFalse(app.exception)
                            self.assertFalse(worker.store.snapshot()[0]["running"])
            finally:
                stopped.set()
                thread.join(timeout=5)
