"""interface Streamlit do ambiente de operações sintéticas do YouFlow AI."""

import sqlite3
from uuid import uuid4

import streamlit as st

import copilot_ui
import incidents_ui
from copilot_store import clean_evidence_text, dashboard
from manual_page import render_manual
from operations_store import Store
from operations_ui import (
    campaign_label,
    campaign_views,
    latest,
    local_time,
    overview,
    producer_view,
    simulation_controls,
)
from simulation_page import render_simulator

st.set_page_config(page_title="YouFlow AI | Operações", page_icon="📈", layout="wide")
st.markdown("""
<style>
.block-container{max-width:1440px;padding-top:2.5rem;padding-bottom:2rem}
[data-testid="stSidebar"]{background:#111E30;border-right:1px solid #293C55}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"]{gap:.35rem}
[data-testid="stSidebar"] button{justify-content:flex-start;text-align:left;border:0;background:transparent;color:#dbe5f2}
[data-testid="stSidebar"] button[kind="primary"],[data-testid="stSidebar"] [data-testid="stBaseButton-primary"]{
    background:#243b30;color:#A3ED09
}
[data-testid="stSidebar"] button:hover{background:#22334a;color:#A3ED09}
[data-testid="stMetric"]{background:#15243A;border:1px solid #293C55;border-radius:14px;padding:16px;min-height:105px}
[data-testid="stMetricValue"]{color:#A3ED09;font-weight:700}
[data-testid="stMetricLabel"]{color:#b8c8db}
[data-testid="stExpander"]{border:1px solid #293C55;border-radius:12px}
.stButton button{border-radius:9px;font-weight:600}
.yf-brand{font-size:25px;color:#A3ED09;font-weight:750;margin:8px 0 16px}
</style>
""", unsafe_allow_html=True)

NAV = {
    "OPERAÇÕES": (
        ("Visão geral", "dashboard"), ("Creators", "groups"), ("Produtores", "warehouse"),
        ("Campanhas", "campaign"), ("Previsões", "monitoring"), ("Alertas operacionais", "notifications_active"),
        ("YouFlow Copilot", "smart_toy"),
    ),
    "LABORATÓRIO": (
        ("Análise manual", "tune"), ("Simulador de campanhas", "play_circle"),
    ),
}


def select_page(name):
    st.session_state["page"] = name


with st.sidebar:
    st.markdown('<div class="yf-brand">▣ YouFlow AI</div>', unsafe_allow_html=True)
    page = st.session_state.setdefault("page", "Visão geral")
    if page == "Desempenho da IA":
        page = st.session_state["page"] = "Visão geral"
    for group, entries in NAV.items():
        st.caption(group)
        for name, icon in entries:
            st.button(name, icon=f":material/{icon}:", key=f"nav_{name}", type="primary" if page == name else "secondary",
                      use_container_width=True, on_click=select_page, args=(name,))
        st.divider()
    st.caption("🟢 Ambiente demonstrativo · Dados sintéticos")


@st.cache_resource
def open_store():
    return Store()


@st.cache_data(show_spinner=False)
def remote_forecast(features):
    store = open_store()
    return store.result(store.submit("forecast", features=features))


def predict(*features):
    return remote_forecast(features)


def generated_request(action, **payload):
    token = st.session_state.setdefault("generated_token", uuid4().hex)
    store = open_store()
    try:
        return store.result(store.submit(f"generated_{action}", session=token, **payload))
    except ValueError:
        st.session_state.pop("campaign_simulation", None)
        raise


st.title({"YouFlow Copilot": ":material/smart_toy: YouFlow Copilot",
          "Alertas operacionais": "Central de Incidentes Operacionais"}.get(page, page))
st.caption("YouFlow AI · Ambiente demonstrativo com dados sintéticos")


@st.fragment(run_every=2)
def operational_page(name):
    try:
        store = open_store()
        snapshot, online = store.snapshot()
    except sqlite3.Error as error:
        st.error(f"Banco operacional indisponível: {error}")
        return
    if snapshot is None:
        st.warning("Backend aguardando inicialização. Execute `python -m operations_backend` no terminal do projeto.")
        return
    state = snapshot["state"]
    session = st.session_state.setdefault("copilot_session", uuid4().hex)
    settings = snapshot.get("copilot", {})
    enabled = online and settings.get("enabled", False)
    public = settings.get("public", False)
    jobs, requests, used = dashboard(store, session, full=name in {"YouFlow Copilot", "Alertas operacionais"})
    status = "Online" if online else "Indisponível · último estado gravado"
    run_status = "Encerrada" if state["hour"] == 24 else "Ativa" if snapshot["running"] else "Pausada"
    st.caption(f'Backend {status} · {run_status} · Hora virtual {state["hour"]:02d}/24 · '
               f'Última atualização {local_time(snapshot["updated"])}')
    if name == "Simulador de campanhas":
        simulation_controls(snapshot, store, online and not public)
        if state["hour"] < 24:
            target = st.selectbox("Produtor da intervenção", list(state["operations"]))
            copilot_ui.intervention_form(store, session, target, online=online, public=public)
            copilot_ui.decisions(store, session, requests, online, public)
        st.subheader("Acionamentos do Copilot")
        for job in [job for job in jobs if job["session"] == "auto"][:10]:
            st.write(f'{job["target"] or "Resumo de encerramento"} · {job["status"]}')
        return
    if name == "Alertas operacionais":
        incidents_ui.render(snapshot, store, session, online, public, jobs, requests)
        return
    if name == "YouFlow Copilot":
        copilot_ui.render(store, session, snapshot, online, jobs, requests, used)
        return
    all_points = latest(state)
    producer = st.selectbox("Filtrar por produtor", ["Todos", *sorted(all_points)], key=f"filter_{name}")
    points = {key: point for key, point in all_points.items() if producer in ("Todos", key)}
    campaigns = {key: snapshot["catalog"][key] for key in state["traffic"]
                 if snapshot["catalog"][key]["producer"] in points}
    if name == "Visão geral":
        with st.container(border=True):
            st.markdown("**Resumo operacional · YouFlow Copilot**")
            summary = next((job for job in jobs if job["kind"] == "summary" and job["answer"]), None)
            if summary:
                st.text(clean_evidence_text(summary["answer"]["resumo"]) or "Abra o diagnóstico para consultar as evidências.")
            else:
                st.caption("Nenhum resumo gerado.")
            copilot_ui.analysis_button(store, session, enabled, "summary", "", "Solicitar resumo",
                                       "Resuma a situação operacional.")
        overview(snapshot, points, campaigns)
    elif name == "Produtores":
        producer_view(state, points, campaigns)
        target = st.selectbox("Produtor para análise do Copilot", list(points))
        if target:
            copilot_ui.analysis_button(store, session, enabled, "producer", target, "Analisar produtor",
                                       f"Analise a situação operacional do produtor {target}.")
    else:
        campaign_views(name, state, campaigns)
        if name in {"Campanhas", "Previsões"} and campaigns:
            target = st.selectbox("Campanha para investigação do Copilot", list(campaigns),
                                  format_func=lambda key: campaign_label(key, campaigns))
            copilot_ui.analysis_button(store, session, enabled, "campaign", target, "Investigar previsão",
                                       f"Compare a previsão atual com a anterior da campanha {target}.")


if page == "Análise manual":
    try:
        _, online = open_store().snapshot()
        if online:
            render_manual(predict)
        else:
            st.warning("Inicie o backend para calcular previsões da análise manual.")
    except (sqlite3.Error, TimeoutError, ValueError) as error:
        st.error(str(error))
elif page == "Simulador de campanhas":
    live, generated = st.tabs(("Replay operacional", "Cenário gerado"))
    with live:
        operational_page(page)
    with generated:
        try:
            _, online = open_store().snapshot()
            if online:
                render_simulator(generated_request)
            else:
                st.warning("Inicie o backend para calcular previsões do cenário gerado.")
        except (sqlite3.Error, TimeoutError, ValueError) as error:
            st.error(str(error))
else:
    operational_page(page)
