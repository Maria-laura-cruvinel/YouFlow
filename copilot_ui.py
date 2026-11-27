"""interface do copilot e aprovação explícita das intervenções."""

from datetime import UTC, datetime
from html import escape
from uuid import uuid4

import streamlit as st

from copilot_store import INPUT_LIMIT, SESSION_LIMIT, api_observation, clean_evidence_text
from groq_client import scrub
from operations_ui import local_time

QUESTIONS = (
    "Quais produtores precisam de atenção?",
    "Quais creators estão contribuindo para a sobrecarga?",
    "Qual é o alerta mais urgente?",
    "Por que a previsão de demanda aumentou?",
    "Qual intervenção pode reduzir o risco?",
    "Gere uma mensagem para o produtor.",
    "Resuma a situação operacional.",
)


def send(store, session, action, **payload):
    try:
        return store.result(store.submit(f"copilot_{action}", session=session, **payload))
    except (ValueError, TimeoutError) as error:
        st.warning(str(error))
        return None


def analysis_button(store, session, enabled, kind, target, label, question):
    if st.button(label, key=f"copilot_{kind}_{target}", disabled=not enabled):
        if send(store, session, "analyze", kind=kind, target=target, question=question):
            st.toast("Análise adicionada à fila do Copilot.")


def diagnosis(job):
    answer = job["answer"]
    if answer is None:
        st.caption(job["error"] or job["status"])
        return
    for field in ("resumo", "diagnostico"):
        if value := clean_evidence_text(answer[field]):
            st.text(value)
    if answer["campaigns"]:
        st.caption("Campanhas associadas · " + " | ".join(answer.get("campaign_labels") or answer["campaigns"]))
    for field, title in (("prioridades", "Prioridades"), ("plano", "Plano de ação")):
        lines = [value for item in answer[field] if (value := clean_evidence_text(item))]
        if lines:
            st.markdown(f"**{title}**")
            for value in lines:
                st.text("• " + value)
    if draft := clean_evidence_text(answer["mensagem"]):
        st.caption("Rascunho para o produtor · use o botão de cópia no bloco")
        st.code(draft, language=None)
    limitations = [value for item in answer["limitacoes"] if (value := clean_evidence_text(item))]
    if limitations:
        st.text("Limitações · " + " · ".join(limitations))
    st.caption("Evidências do backend")
    alerts = answer["evidence"].get("alertas", [])
    if alerts:
        st.dataframe([{
            "Alerta": row["id"], "Produtor": row["producer"], "Risco": row["priority"],
            "Demanda": row["demand"], "Capacidade": row["capacity"], "Acúmulo": row["excess"],
        } for row in alerts], hide_index=True)
    st.json(answer["evidence"], expanded=False)
    st.caption(f'Hora virtual {answer["hour"]:02d} · {answer["model"]} · {answer["analyzed_at"]} UTC')


def intervention_form(store, session, producer, *, alert=None, online=True, public=False):
    scope = alert or producer
    with st.form(f"copilot_intervention_{scope}"):
        extra = st.number_input("Vagas adicionais por hora", 1, 1000, 5)
        note = st.text_input("Motivo da intervenção", max_chars=INPUT_LIMIT)
        simulate = st.form_submit_button("Simular intervenção", disabled=not online)
        propose = st.form_submit_button("Solicitar intervenção", disabled=not online or public)
    if simulate:
        result = send(store, session, "simulate", producer=producer, extra=extra)
        if result:
            st.session_state[f"copilot_sim_{scope}"] = result
    if propose:
        if send(store, session, "propose", producer=producer, extra=extra, note=scrub(note), alert=alert):
            st.toast("Solicitação pendente de aprovação.")
    result = st.session_state.get(f"copilot_sim_{scope}")
    if result:
        st.write(f'Risco {result["risk_before"]} → {result["risk_after"]} · '
                 f'Capacidade {result["capacity_before"]} → {result["capacity_after"]} · '
                 f'Acúmulo {result["excess_before"]} → {result["excess_after"]}')


def decisions(store, session, rows, online, public):
    for row in rows:
        heading = f'{row["producer"]} · +{row["extra"]} vagas/h · {row["status"]}'
        with st.expander(heading):
            st.text(row["note"])
            if row["result"]:
                st.json(row["result"], expanded=False)
            if row["status"] == "Pendente" and not public:
                yes, no = st.columns(2)
                approve = yes.button("Aprovar e aplicar", key=f'approve_{row["id"]}', disabled=not online)
                reject = no.button("Rejeitar", key=f'reject_{row["id"]}', disabled=not online)
                if approve or reject:
                    try:
                        store.result(store.submit("copilot_decide", session=session, id=row["id"], approve=approve))
                    except (ValueError, TimeoutError) as error:
                        st.warning(str(error))
                    else:
                        st.rerun()


WORKSPACE_STYLE = """
<style>
.st-key-copilot_workspace {color:#F1F5F9}
.st-key-copilot_workspace [data-testid="stVerticalBlockBorderWrapper"] {border-color:#293C55;border-radius:14px}
.st-key-copilot_workspace [data-testid="stMetric"] {background:#15243A;color:#F1F5F9;border-color:#293C55;min-height:92px}
.st-key-copilot_workspace [data-testid="stMetricLabel"] {color:#9EAFC5}
.st-key-copilot_summary [data-testid="stVerticalBlockBorderWrapper"],
.st-key-copilot_chat [data-testid="stVerticalBlockBorderWrapper"] {background:#15243A}
.st-key-copilot_workspace [data-testid="stChatMessage"] {border:1px solid #293C55;border-radius:12px;padding:.65rem}
.st-key-copilot_workspace [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {background:#253a36}
.st-key-copilot_workspace [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarAssistant"]) {background:#15243A}
.st-key-copilot_workspace [data-testid="stText"] {white-space:pre-wrap;overflow-wrap:anywhere}
.st-key-copilot_workspace [data-testid="stRadio"] label {padding:.2rem .32rem; border-radius:7px}
.yf-copilot-status {border:1px solid #293C55;border-radius:12px;padding:.85rem 1rem;background:#15243A}
.yf-copilot-status strong {color:var(--signal)}
.yf-copilot-status small {color:#9EAFC5;display:block;margin-top:.25rem}
</style>
"""

WAITING = {"Pendente", "Em andamento"}
FAILED = {"Falhou", "Indisponível"}
ANALYSIS_FILTERS = {
    "Recentes": None, "Concluídas": {"Concluído"}, "Pendentes": WAITING, "Indisponíveis": FAILED,
}


def error_label(error):
    if error == "Groq HTTP 401":
        return "Falha de autenticação", "#FB7185"
    if error == "Groq HTTP 403":
        return "Acesso ao Groq recusado", "#FB7185"
    if error == "Groq HTTP 429" or (error and "Limite do Copilot" in error):
        return "Limite de requisições", "#FBBF24"
    if error == "Tempo limite ou conexão indisponível":
        return "Falha de conexão ou tempo limite", "#FBBF24"
    if error == "Tempo limite excedido":
        return "Tempo limite excedido", "#FBBF24"
    if error == "Groq HTTP 400":
        return "Requisição recusada pela API", "#FB7185"
    return "Groq indisponível", "#FB7185"


def api_label(online, enabled, observation):
    if not online:
        return "Backend indisponível", "#FB7185"
    if not enabled:
        return "Copilot desativado ou sem credencial", "#9EAFC5"
    if observation is None:
        return "Configurado · aguardando primeira resposta", "#6C9DD5"
    if observation["status"] == "ok":
        return "Groq respondeu à última requisição", "#A3ED09"
    return error_label(observation["error"])


def show_time(value):
    return local_time(datetime.fromtimestamp(value, UTC).isoformat())


def retry(store, session, enabled, job, scope):
    if job["status"] not in FAILED:
        return
    label, _ = error_label(job["error"])
    st.caption(f'{label} · {job["error"] or job["status"]}')
    if st.button("Tentar novamente", icon=":material/refresh:", key=f"copilot_retry_{scope}_{job['id']}",
                 disabled=not enabled):
        if send(store, session, "analyze", kind=job["kind"], target=job["target"], question=job["question"],
                retry=job["id"]):
            st.toast("Nova tentativa adicionada à fila.")


def conversation(store, session, can_send, jobs):
    chat = [job for job in jobs if job["session"] == session and job["kind"] == "chat"]
    threads = {}
    for job in reversed(chat):
        threads.setdefault(job["target"], []).append(job)
    header, action = st.columns([2, 1], vertical_alignment="center")
    header.subheader("Workspace de IA")
    active = st.session_state.setdefault("copilot_thread", next(iter(reversed(threads)), ""))
    if action.button("Nova conversa", icon=":material/add:", width="stretch"):
        active = f"chat-{uuid4().hex}"
        st.session_state["copilot_thread"] = active
        st.session_state.pop("copilot_thread_picker", None)
    options = list(reversed(threads))
    if active not in options:
        options.insert(0, active)
    active = st.selectbox("Histórico de conversas", options, index=options.index(active),
                          format_func=lambda key: threads[key][0]["question"][:60] if key in threads else "Nova conversa",
                          key="copilot_thread_picker")
    st.session_state["copilot_thread"] = active
    with st.container(height=410, border=False, key="copilot_messages"):
        if not threads.get(active):
            st.markdown("**Como posso ajudar sua operação?**")
            st.caption("Investigue alertas, analise campanhas ou explore intervenções.")
            st.caption("SUGESTÕES DE INVESTIGAÇÃO")
            columns = st.columns(2)
            for index, question in enumerate(QUESTIONS):
                if columns[index % 2].button(question, key=f"copilot_quick_{index}", width="stretch", disabled=not can_send):
                    if send(store, session, "analyze", kind="chat", target=active, question=question):
                        st.rerun()
        for job in threads.get(active, []):
            with st.chat_message("user"):
                st.text(job["question"])
            with st.chat_message("assistant", avatar=":material/smart_toy:"):
                if job["status"] in WAITING:
                    st.info("Aguardando a fila." if job["status"] == "Pendente" else "Análise em processamento.")
                elif job["answer"]:
                    diagnosis(job)
                else:
                    retry(store, session, can_send, job, "chat")
    question = st.chat_input("Pergunte sobre a operação…", max_chars=INPUT_LIMIT, disabled=not can_send, key="copilot_prompt")
    if question and send(store, session, "analyze", kind="chat", target=active, question=scrub(question)):
        st.rerun()


def analyses(store, session, can_send, snapshot, jobs, requests):
    st.subheader("Central de análises")
    selected = st.radio("Filtrar análises", list(ANALYSIS_FILTERS), horizontal=True,
                        key="copilot_analysis_filter", label_visibility="collapsed")
    allowed = ANALYSIS_FILTERS[selected]
    groups = {}
    for job in jobs:
        if job["kind"] != "chat":
            key = job["target"] if job["kind"] == "alert" else f'job-{job["id"]}'
            groups.setdefault(key, []).append(job)
    visible = []
    for key, versions in groups.items():
        matches = [job for job in versions if allowed is None or job["status"] in allowed]
        if matches:
            visible.append((key, versions, matches[0]))
    alerts = {row["id"]: row for row in snapshot["alerts"]}
    selected_group = st.session_state.setdefault("copilot_analysis_open", visible[0][0] if visible else None)
    if selected_group is None and visible:
        selected_group = st.session_state["copilot_analysis_open"] = visible[0][0]
    with st.container(height=510, border=False):
        if not visible:
            st.caption("Nenhuma análise neste recorte.")
        for key, versions, job in visible:
            answer = job["answer"] or {}
            alert = alerts.get(key, {})
            producer = alert.get("producer_name") or alert.get("producer") or answer.get("producer")
            name = producer or (job["target"] if job["target"] else "Resumo operacional")
            icon = ":material/check_circle:" if job["answer"] else ":material/schedule:" if job["status"] in WAITING else ":material/error:"
            with st.container(key=f"copilot_analysis_card_{key}", border=True):
                if st.button(f'{name} · {job["status"]}', icon=icon, width="stretch", key=f"copilot_open_{key}",
                             type="primary" if selected_group == key else "secondary"):
                    selected_group = st.session_state["copilot_analysis_open"] = key
                st.caption(f'{job["target"] or "Resumo"} · {show_time(job["created"])} · {len(versions)} versão(ões)')
                if selected_group != key:
                    continue
                identifiers = [item["id"] for item in versions]
                remembered = st.session_state.setdefault("copilot_versions", {})
                previous = remembered.get(key, job["id"])
                version = st.selectbox("Versão do diagnóstico", identifiers,
                                       index=identifiers.index(previous) if previous in identifiers else versions.index(job),
                                       key=f"copilot_version_{key}",
                                       format_func=lambda identifier, rows=versions: next(
                                           f'{show_time(item["created"])} · {item["status"]}'
                                           for item in rows if item["id"] == identifier
                                       ))
                remembered[key] = version
                displayed = next(item for item in versions if item["id"] == version)
                if displayed["answer"] or displayed["status"] in WAITING:
                    diagnosis(displayed)
                else:
                    retry(store, session, can_send, displayed, "analysis")
                related = [row for row in requests if row["alert"] == key] if job["kind"] == "alert" else []
                if job["kind"] == "alert" and st.button("Consultar intervenções", key=f"copilot_jump_{key}"):
                    st.session_state["copilot_intervention_filter"] = key
                    st.toast(f"Seção de intervenções filtrada para {key}.")
                if related:
                    st.caption(f"{len(related)} solicitações vinculadas.")


def render(store, session, snapshot, online, jobs, requests, used):
    settings = snapshot.get("copilot", {})
    enabled = settings.get("enabled", False)
    public = settings.get("public", False)
    can_send = online and enabled and used < SESSION_LIMIT
    observation = api_observation(store)
    status, color = api_label(online, enabled, observation)
    detail = f'Última tentativa registrada · {show_time(observation["created"])}' if observation else ""
    with st.container(key="copilot_workspace"):
        st.markdown(WORKSPACE_STYLE, unsafe_allow_html=True)
        st.markdown(
            f'<div class="yf-copilot-status" style="--signal:{color}"><strong>● {escape(status)}</strong>'
            f'<small>{escape(settings.get("model") or "Groq")} · {escape(detail)}</small></div>', unsafe_allow_html=True,
        )
        st.progress(min(used / SESSION_LIMIT, 1), text=f"{used} de {SESSION_LIMIT} requisições da sessão")
        completed = [job for job in jobs if job["status"] == "Concluído" and job["kind"] != "chat"]
        for column, (label, value) in zip(st.columns(3), (
            ("Análises realizadas", len(completed)),
            ("Alertas investigados", len({job["target"] for job in completed if job["kind"] == "alert"})),
            ("Ações pendentes", sum(row["status"] == "Pendente" for row in requests)),
        )):
            column.metric(label, value)
        with st.container(border=True, key="copilot_summary"):
            st.subheader("Resumo inteligente da operação")
            summary = next((job for job in completed if job["kind"] == "summary"), None)
            recent = next((job for job in jobs if job["kind"] == "summary"), None)
            if summary:
                st.text(clean_evidence_text(summary["answer"]["resumo"]) or "Consulte as evidências do resumo na central.")
                st.caption(f'Gerado em {show_time(summary["created"])}')
            elif recent:
                diagnosis(recent)
                retry(store, session, can_send, recent, "summary")
            else:
                st.caption("Nenhum resumo operacional armazenado.")
            analysis_button(store, session, can_send, "summary", "", "Solicitar resumo", QUESTIONS[-1])
        left, right = st.columns([65, 35], gap="medium")
        with left, st.container(border=True, key="copilot_chat"):
            conversation(store, session, can_send, jobs)
        with right, st.container(border=True, key="copilot_analyses"):
            analyses(store, session, can_send, snapshot, jobs, requests)
        with st.container(border=True, key="copilot_interventions"):
            st.subheader("Intervenções")
            incident = st.session_state.get("copilot_intervention_filter")
            if incident:
                st.caption(f"Solicitações vinculadas a {incident}")
                if st.button("Mostrar todas as solicitações"):
                    del st.session_state["copilot_intervention_filter"]
                    st.rerun()
            producers = list(snapshot["state"]["operations"])
            if producers:
                producer = st.selectbox("Produtor para simulação", producers)
                intervention_form(store, session, producer, online=online, public=public)
            decisions(store, session, [row for row in requests if not incident or row["alert"] == incident], online, public)
