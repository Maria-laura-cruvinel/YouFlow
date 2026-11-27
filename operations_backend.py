"""execute com python -m operations_backend. O relógio virtual funciona mesmo com o navegador fechado."""

import json
import os
import time
from dataclasses import asdict
from datetime import UTC, datetime
from functools import partial
from threading import Event, Thread
from uuid import uuid4

from copilot import Copilot, compact_context, simulated
from copilot_store import INPUT_LIMIT, SESSION_INTERVAL, SESSION_LIMIT, dump, enqueue, propose, usage
from forecasting import load_optimized
from groq_client import Groq, load_local_env, scrub
from model import evaluate_selection, predict, train
from operations_store import Store
from simulation import HORIZON, PRODUCERS, advance, increase_capacity, start
from src.simulation.clock import SPEEDS, Clock
from src.simulation.engine import advance_replay, intervene, start_replay
from src.simulation.events import load_dataset
from src.simulation.scenarios import matches


def timestamp():
    return datetime.now(UTC).isoformat(timespec="seconds")


class Worker:
    def __init__(self, store, data, forecast, metrics, now=time.monotonic, ai=None):
        self.store, self.data, self.forecast, self.metrics = store, data, forecast, metrics
        self.now = now
        self.owner = uuid4().hex
        self.ai = ai
        self.public = os.environ.get("YOUFLOW_PUBLIC", "false").lower() == "true"
        self.summary_at_end = os.environ.get("GROQ_SUMMARY_AT_END", "false").lower() == "true"
        self.alerts = []
        self.generated = {}
        self.speed = "Normal"
        self.clock = Clock()
        self.state = None
        self.updated = timestamp()
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT heartbeat,payload FROM dashboard WHERE id=1").fetchone()
            if previous and time.time() - previous["heartbeat"] < 5:
                raise RuntimeError("Já existe um backend ativo.")
            if previous:
                self.alerts = json.loads(previous["payload"])["alerts"]
            db.execute("UPDATE commands SET done=1,result=? WHERE done=0",
                       (json.dumps({"error": "O backend reiniciou."}),))
            db.execute("""UPDATE copilot_jobs SET status='Indisponível',error='O backend reiniciou.'
                          WHERE status IN ('Pendente','Em andamento')""")
            self.start("Demonstração YouFlow" if self.public else "Campanhas simultâneas", None, None)
            self.publish(db)

    def start(self, scenario, producers, campaigns):
        producers = list(self.data.backlogs) if producers is None else producers
        available = [key for key, campaign in self.data.campaigns.items()
                     if campaign.producer in producers and matches(campaign, scenario)]
        campaigns = available if campaigns is None else campaigns
        if not campaigns or any(key not in available for key in campaigns):
            raise ValueError("Selecione ao menos uma campanha compatível.")
        state = start_replay(self.data, tuple(sorted(self.data.backlogs)), tuple(campaigns), scenario, self.forecast)
        for alert in self.alerts:
            if alert["status"] != "Encerrado":
                alert["status"] = "Encerrado"
        self.state = state
        self.run_id = uuid4().hex
        self.clock = self.clock.resume(self.now(), SPEEDS[self.speed])
        self.observe()

    def observe(self):
        self.updated = timestamp()
        latest = {point.producer: point for point in self.state.snapshots}
        for producer, point in latest.items():
            alert = next((entry for entry in reversed(self.alerts)
                          if entry["producer"] == producer and entry["status"] != "Encerrado"), None)
            if point.risk == "Normal":
                if alert:
                    alert["status"] = "Encerrado"
                continue
            if alert is None:
                alert = {"id": f"ALT-{len(self.alerts) + 1:04}", "producer": producer,
                         "opened": self.updated, "hour": point.hour, "status": "Aberto", "interventions": []}
                self.alerts.append(alert)
            alert.update(priority=point.risk, demand=point.demand, capacity=point.capacity, excess=point.excess,
                         campaigns=[key for key in self.state.traffic if self.data.campaigns[key].producer == producer],
                         diagnosis=(f"{point.operations.pending} pendentes + {point.future} previstos nas campanhas "
                                    f"+ {point.external_future} previstos de outros canais, ante {point.capacity} vagas."),
                         recommendation=(
                             "Revise a fila pendente e planeje a expedição do próximo turno."
                             if point.hour == HORIZON else
                             "Confirme as vagas disponíveis com o produtor e avalie ampliar a expedição."
                         ))

    def advance(self):
        self.state = advance_replay(self.state, self.state.hour, self.data, self.forecast)
        if self.state.hour == HORIZON:
            self.clock = self.clock.pause()
        elif self.clock.deadline is not None:
            self.clock = self.clock.resume(self.now(), SPEEDS[self.speed])
        self.observe()

    def command(self, action, payload, db=None):
        if action.startswith("copilot_"):
            return self.copilot_command(db, action, payload)
        if self.public and action in {"start", "reset", "pause", "resume", "speed", "advance", "intervene", "review"}:
            raise ValueError("A operação compartilhada está em modo público de leitura.")
        if action == "forecast":
            return self.forecast(*payload["features"])
        if action.startswith("generated_"):
            return self.generated_command(action, payload)
        if action == "start":
            self.start(payload["scenario"], payload.get("producers"), payload.get("campaigns"))
        elif action == "reset":
            self.start(self.state.scenario, list(self.state.operations), list(self.state.traffic))
        elif action == "pause":
            self.clock = self.clock.pause()
        elif action == "resume" and self.state.hour < HORIZON:
            self.clock = self.clock.resume(self.now(), SPEEDS[self.speed])
        elif action == "speed":
            seconds = SPEEDS[payload["speed"]]
            self.speed = payload["speed"]
            if self.clock.deadline is not None:
                self.clock = self.clock.resume(self.now(), seconds)
        elif action == "advance" and self.state.hour == payload["hour"]:
            self.advance()
        elif action == "intervene":
            raise ValueError("Solicite a intervenção e aprove a solicitação antes de aplicar.")
        elif action == "review":
            self.human_action(action, payload)
        return None

    def copilot_command(self, db, action, payload):
        session = payload.get("session", "")
        if (not isinstance(session, str) or len(session) != 32
                or any(char not in "0123456789abcdef" for char in session)):
            raise ValueError("Sessão inválida.")
        context = compact_context(self.payload(), self.run_id)
        if action == "copilot_analyze":
            if not self.ai or not self.ai.enabled:
                raise ValueError("Copilot desabilitado ou sem credencial.")
            kind = payload.get("kind")
            question = scrub(payload.get("question", "")).strip()
            target = payload.get("target", "")
            if kind not in {"chat", "summary", "producer", "campaign", "alert"} or not 0 < len(question) <= INPUT_LIMIT:
                raise ValueError("Solicitação inválida ou acima de 1.200 caracteres.")
            valid = {"alert": {row["id"] for row in context["alerts"]}, "producer": context["producers"],
                     "campaign": context["campaigns"]}
            if kind in valid and target not in valid[kind]:
                raise ValueError("Referência operacional indisponível.")
            if usage(db, session) >= SESSION_LIMIT:
                raise ValueError("Limite da sessão atingido.")
            if retry_id := payload.get("retry"):
                original = db.execute("""SELECT * FROM copilot_jobs WHERE id=? AND session IN (?, 'auto')
                                         AND status IN ('Falhou','Indisponível')""", (retry_id, session)).fetchone()
                if not original or (original["kind"], original["target"], original["question"]) != (kind, target, question):
                    raise ValueError("A análise não pode ser repetida.")
                last = db.execute("SELECT max(created) FROM copilot_usage WHERE session=?", (session,)).fetchone()[0]
                if last is not None and time.time() - last < SESSION_INTERVAL:
                    raise ValueError("Aguarde o intervalo mínimo antes de tentar novamente.")
                return enqueue(db, session, kind, target, question, context, ["retry", retry_id])
            return enqueue(db, session, kind, target, question, context, [self.run_id, self.state.hour])
        if action in {"copilot_simulate", "copilot_propose"}:
            producer, extra = payload["producer"], payload["extra"]
            simulation = simulated(context, producer, extra)
            if action == "copilot_simulate":
                return simulation
            if self.public:
                raise ValueError("Aprovações estão disponíveis apenas na operação privada.")
            alert = payload.get("alert")
            if alert and not any(row["id"] == alert and row["producer"] == producer for row in context["alerts"]):
                raise ValueError("Alerta incompatível ou encerrado.")
            return propose(db, session, context, producer, extra, scrub(payload["note"]), alert)
        if action == "copilot_decide":
            if self.public or type(payload.get("approve")) is not bool:
                raise ValueError("Decisão inválida.")
            row = db.execute("SELECT * FROM copilot_requests WHERE id=? AND session=? AND status='Pendente'",
                             (payload["id"], session)).fetchone()
            if row is None:
                raise ValueError("Solicitação já decidida ou indisponível.")
            result = None
            status = "Rejeitada"
            if payload["approve"]:
                if row["run"] != self.run_id:
                    raise ValueError("A solicitação pertence a uma rodada encerrada.")
                result = simulated(context, row["producer"], row["extra"])
                self.human_action("intervene", dict(producer=row["producer"], extra=row["extra"],
                                                   alert=row["alert"], note=row["note"]))
                status = "Aprovada e aplicada"
            db.execute("""UPDATE copilot_requests SET status=?,decision_at=?,decided_by=?,result=? WHERE id=?""",
                       (status, time.time(), session, dump(result) if result else None, row["id"]))
            return result
        raise ValueError("Comando do Copilot desconhecido.")

    def generated_command(self, action, payload):
        token = payload["session"]
        if action == "generated_reset":
            self.generated.pop(token, None)
            return None
        if action == "generated_start":
            producer = next((item for item in PRODUCERS if item.name == payload["producer"]), None)
            if producer is None:
                raise ValueError("Produtor desconhecido.")
            creators = tuple(creator for creator in producer.creators if creator.name in payload["creators"])
            state = start(producer, creators, payload["scenario"], 42, self.forecast)
        else:
            if token not in self.generated:
                raise ValueError("Cenário anterior indisponível. Inicie uma nova rodada.")
            state = self.generated[token]
            if action == "generated_advance":
                state = advance(state, payload["hour"], self.forecast)
            elif action == "generated_intervene":
                state = increase_capacity(state, payload["extra"])
        self.generated[token] = state
        return asdict(state)

    def human_action(self, action, payload):
        alert = None
        if payload.get("alert"):
            alert = next((row for row in self.alerts if row["id"] == payload["alert"]
                          and row["status"] != "Encerrado"), None)
            if alert is None:
                raise ValueError("O alerta já foi encerrado.")
        note = scrub(payload.get("note", "")).strip()
        if not note:
            raise ValueError("Informe o registro da ação humana.")
        if action == "intervene":
            if self.state.hour >= HORIZON:
                raise ValueError("O horizonte de expedição já encerrou.")
            producer = alert["producer"] if alert else payload["producer"]
            extra = int(payload["extra"])
            self.state = intervene(self.state, producer, extra, self.data)
            if alert is None:
                alert = next((row for row in reversed(self.alerts)
                              if row["producer"] == producer and row["status"] != "Encerrado"), None)
        if alert:
            alert["status"] = "Em análise"
            alert["interventions"].append({"timestamp": timestamp(), "hour": self.state.hour, "note": note,
                                           "extra": payload.get("extra")})
        self.observe()

    def payload(self):
        state = asdict(self.state)
        for row, point in zip(state["snapshots"], self.state.snapshots):
            row.update(demand=point.demand, risk=point.risk, excess=point.excess)
        return {"state": state, "alerts": self.alerts, "updated": self.updated,
                   "running": self.clock.deadline is not None, "speed": self.speed, "metrics": self.metrics,
                   "copilot": {"enabled": bool(self.ai and self.ai.enabled), "model": self.ai.model if self.ai else None,
                               "public": self.public},
                   "catalog": {key: asdict(campaign) for key, campaign in self.data.campaigns.items()}}

    def publish(self, db):
        payload = self.payload()
        if self.ai and self.ai.enabled:
            context = compact_context(payload, self.run_id)
            for row in context["alerts"]:
                if row["priority"] not in {"Alto", "Crítico"}:
                    continue
                try:
                    enqueue(db, "auto", "alert", row["id"], "Analise o alerta e prepare um plano e rascunho.",
                            context, [self.run_id, row["id"], row["priority"]])
                except ValueError:
                    break
            if self.summary_at_end and self.state.hour == HORIZON:
                try:
                    enqueue(db, "auto", "summary", "", "Resuma o encerramento da operação.", context, self.run_id)
                except ValueError:
                    pass
        db.execute("INSERT OR REPLACE INTO dashboard VALUES(1,?,?,?)",
                   (json.dumps(payload), time.time(), self.owner))

    def step(self):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT owner FROM dashboard WHERE id=1").fetchone()["owner"] != self.owner:
                raise RuntimeError("Outro backend assumiu a execução.")
            pending = db.execute("SELECT * FROM commands WHERE done=0 ORDER BY id").fetchall()
            for row in pending:
                try:
                    result = {"value": self.command(row["action"], json.loads(row["payload"]), db)}
                except (ValueError, KeyError, TypeError) as error:
                    result = {"error": scrub(str(error))}
                db.execute("UPDATE commands SET done=1,result=? WHERE id=?", (json.dumps(result), row["id"]))
            if self.clock.due(self.now()):
                self.advance()
            if self.public and self.state.hour == HORIZON and time.time() - datetime.fromisoformat(self.updated).timestamp() >= 30:
                self.start("Demonstração YouFlow", None, None)
            if pending or self.updated != getattr(self, "published_update", None) or self.state.hour != getattr(
                self, "published_hour", None
            ):
                self.publish(db)
                self.published_update, self.published_hour = self.updated, self.state.hour
            else:
                db.execute("UPDATE dashboard SET heartbeat=? WHERE id=1", (time.time(),))
            db.execute("DELETE FROM commands WHERE done=1 AND created < ?", (time.time() - 600,))


def main():
    load_local_env()
    client = Groq()
    try:
        forecast, metrics = load_optimized()
    except FileNotFoundError:
        if os.environ.get("YOUFLOW_REQUIRE_MODELS", "false").lower() == "true":
            raise SystemExit("Artefatos de previsão ausentes. Gere data/models antes de construir a imagem.") from None
        models, _ = train()
        metrics = evaluate_selection()
        forecast = partial(predict, models)
        print("Artefatos otimizados ausentes. Execute python -m optimize_forecasting para gerá-los.", flush=True)
    worker = Worker(Store(), load_dataset(), forecast, metrics, ai=client)
    stop = Event()
    background = Thread(target=Copilot(worker.store, client).run, args=(stop,), daemon=True)
    background.start()
    print("YouFlow AI · Backend ativo · Dados sintéticos", flush=True)
    try:
        while True:
            worker.step()
            time.sleep(.35)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        with worker.store.connection() as db:
            db.execute("UPDATE dashboard SET heartbeat=0 WHERE owner=?", (worker.owner,))


if __name__ == "__main__":
    main()
