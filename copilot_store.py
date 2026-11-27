"""fila persistente, histórico, aprovações e orçamento do copilot."""

import hashlib
import json
import re
import time

SESSION_LIMIT = 20
SESSION_INTERVAL = 10
INPUT_LIMIT = 1200


def clean_evidence_text(text, known_ids=None):
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
    kept = []
    for sentence in sentences:
        if "[ver evidências]" in sentence:
            continue
        if known_ids is not None:
            references = re.findall(r"\b(?:ALT-\d+|CA\d+|PR\d+|[PC]\d+)\b", sentence)
            if any(ref not in known_ids and ref not in {"P10", "P50", "P90"} for ref in references):
                continue
            prose = re.sub(r"\b(?:ALT-\d+|CA\d+|PR\d+|[PC]\d+)\b", "", sentence)
            if re.search(r"\d", prose):
                continue
        if sentence.strip():
            kept.append(sentence.strip())
    return " ".join(kept)

SCHEMA = """
CREATE TABLE IF NOT EXISTS copilot_jobs (
    id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, session TEXT NOT NULL,
    kind TEXT NOT NULL, target TEXT NOT NULL, question TEXT NOT NULL, context TEXT NOT NULL,
    created REAL NOT NULL, status TEXT NOT NULL, answer TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS copilot_usage (
    id INTEGER PRIMARY KEY, session TEXT NOT NULL, job INTEGER NOT NULL,
    created REAL NOT NULL, input_tokens INTEGER, output_tokens INTEGER, status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS copilot_usage_session ON copilot_usage(session, created);
CREATE INDEX IF NOT EXISTS copilot_jobs_session ON copilot_jobs(session, id);
CREATE TABLE IF NOT EXISTS copilot_requests (
    id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, session TEXT NOT NULL,
    run TEXT NOT NULL, producer TEXT NOT NULL, extra INTEGER NOT NULL,
    alert TEXT, note TEXT NOT NULL, created REAL NOT NULL, status TEXT NOT NULL DEFAULT 'Pendente',
    decision_at REAL, decided_by TEXT, result TEXT
);
"""


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def enqueue(db, session, kind, target, question, context, key=None):
    fingerprint = hashlib.sha256(dump([session, kind, target, question, key or context]).encode()).hexdigest()
    existing = db.execute("SELECT id FROM copilot_jobs WHERE fingerprint=?", (fingerprint,)).fetchone()
    if existing:
        return existing["id"]
    if db.execute("SELECT count(*) FROM copilot_jobs WHERE status IN ('Pendente','Em andamento')").fetchone()[0] >= 50:
        raise ValueError("A fila do Copilot está cheia.")
    return db.execute("""INSERT INTO copilot_jobs
                      (fingerprint,session,kind,target,question,context,created,status) VALUES (?,?,?,?,?,?,?,'Pendente')""",
                      (fingerprint, session, kind, target, question, dump(context), time.time())).lastrowid


def usage(db, session):
    return db.execute("SELECT count(*) FROM copilot_usage WHERE session=?", (session,)).fetchone()[0]


def reserve(db, session, job, daily, now=None):
    now = time.time() if now is None else now
    db.execute("BEGIN IMMEDIATE")
    if db.execute("SELECT count(*) FROM copilot_usage WHERE created > ?", (now - 86400,)).fetchone()[0] >= daily:
        return None
    if session != "auto" and usage(db, session) >= SESSION_LIMIT:
        return None
    last = db.execute("SELECT max(created) FROM copilot_usage WHERE session=?", (session,)).fetchone()[0]
    if last is not None and now - last < SESSION_INTERVAL:
        return None
    return db.execute("INSERT INTO copilot_usage(session,job,created,status) VALUES (?,?,?,'reservada')",
                      (session, job, now)).lastrowid


def propose(db, session, context, producer, extra, note, alert=None):
    if len(note.strip()) < 3 or len(note) > INPUT_LIMIT:
        raise ValueError("Descreva a intervenção em até 1.200 caracteres.")
    key = hashlib.sha256(dump([session, context["run"], producer, extra, alert, note]).encode()).hexdigest()
    db.execute("""INSERT OR IGNORE INTO copilot_requests
               (fingerprint,session,run,producer,extra,alert,note,created) VALUES (?,?,?,?,?,?,?,?)""",
               (key, session, context["run"], producer, extra, alert, note, time.time()))
    return db.execute("SELECT id FROM copilot_requests WHERE fingerprint=?", (key,)).fetchone()["id"]


def dashboard(store, session, *, full=False):
    with store.connection() as db:
        jobs = db.execute("""SELECT id,session,kind,target,question,created,status,answer,error
                           FROM copilot_jobs WHERE session IN (?, 'auto') ORDER BY id DESC LIMIT ?""",
                          (session, -1 if full else 80)).fetchall()
        requests = db.execute("""SELECT id,producer,extra,alert,note,status,created,decision_at,result
                                FROM copilot_requests WHERE session=? ORDER BY id DESC LIMIT ?""",
                                  (session, -1 if full else 40)).fetchall()
        return (
            [{**dict(row), "answer": json.loads(row["answer"]) if row["answer"] else None} for row in jobs],
            [{**dict(row), "result": json.loads(row["result"]) if row["result"] else None} for row in requests],
            usage(db, session),
        )


def api_observation(store):
    with store.connection() as db:
        row = db.execute("""SELECT u.created, u.status, j.error FROM copilot_usage u
                            JOIN copilot_jobs j ON j.id=u.job WHERE u.status!='reservada'
                            ORDER BY u.id DESC LIMIT 1""").fetchone()
    return dict(row) if row else None
