"""central de incidentes operacionais baseada nos registros do backend."""

from datetime import UTC, datetime
from html import escape

import plotly.graph_objects as go
import streamlit as st

import copilot_ui
from operations_ui import PRIORITY, campaign_label, local_time, request

RISK = {"Crítico": "#FB7185", "Alto": "#FB923C", "Atenção": "#FBBF24"}
STYLE = """
<style>
.st-key-incidents [data-testid="stVerticalBlockBorderWrapper"] {border-color:#293C55;border-radius:14px}
.st-key-incidents [data-testid="stMetric"] {background:#15243A;border-color:#293C55;min-height:85px}
.yf-incident-kpi {padding:.8rem 1rem;background:#15243A;border:1px solid #293C55;border-radius:12px;color:#9EAFC5}
.yf-incident-kpi strong {display:block;color:var(--accent);font-size:1.7rem}
.yf-incident-meta {font-size:.82rem;color:#9EAFC5}
.yf-incident-meter {height:5px;background:#293C55;border-radius:6px;overflow:hidden;margin:.4rem 0}
.yf-incident-meter span {display:block;height:100%;border-radius:6px}
.st-key-incidents [data-testid="stText"] {white-space:pre-wrap;overflow-wrap:anywhere}
</style>
"""


def scoped_alerts(rows, scope, producer, risk, status, order):
    result = [row for row in rows if (
        (scope == "Todos" or (row["status"] == "Encerrado") == (scope == "Histórico"))
        and producer in ("Todos", row["producer"])
        and risk in ("Todas", row["priority"]) and status in ("Todos", row["status"])
    )]
    result.sort(key=lambda row: (datetime.fromisoformat(row["opened"]), row["id"]), reverse=True)
    if order == "Maior prioridade":
        result.sort(key=lambda row: PRIORITY.get(row["priority"], len(PRIORITY)))
    return result


def name(row):
    return row.get("producer_name") or row["producer"]


def select(identifier):
    st.session_state["incident_selected"] = identifier


def card(row, selected):
    identifier = row["id"]
    color = RISK.get(row["priority"], "#6C9DD5")
    utilization = row["demand"] / row["capacity"] * 100 if row["capacity"] else None
    width = min(100, utilization) if utilization is not None else (100 if row["demand"] else 0)
    label = f"{utilization:.0f}%" if utilization is not None else "Sem capacidade restante"
    with st.container(border=True, key=f"incident_card_{identifier}"):
        st.button(f'{name(row)} · {identifier}', icon=":material/arrow_forward:",
                  type="primary" if identifier == selected else "secondary", width="stretch",
                  key=f"incident_open_{identifier}", on_click=select, args=(identifier,))
        st.markdown(
            f'<div class="yf-incident-meta">{escape(local_time(row["opened"]))} · '
            f'<b style="color:{color}">{escape(row["priority"])}</b> · {escape(row["status"])}</div>'
            f'<div class="yf-incident-meter"><span style="width:{width:g}%;background:{color}"></span></div>'
            f'<div class="yf-incident-meta">Utilização projetada · {label}</div>', unsafe_allow_html=True,
        )


def demand_chart(row):
    fig = go.Figure(go.Bar(y=["Demanda projetada", "Capacidade restante"],
                           x=[row["demand"], row["capacity"]], orientation="h",
                           marker_color=["#A3ED09", "#6C9DD5"], texttemplate="%{x}", textposition="auto"))
    fig.update_layout(height=190, margin={"l": 4, "r": 12, "t": 8, "b": 10}, showlegend=False,
                      paper_bgcolor="#15243A", plot_bgcolor="#15243A", font_color="#F1F5F9",
                      yaxis={"autorange": "reversed"}, xaxis={"gridcolor": "#293C55", "rangemode": "tozero"})
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False}, key="incident_demand")


def timeline(row, requests):
    events = [(row["opened"], "Aberto", f'Hora virtual {row["hour"]:02d}')]
    events.extend((item["timestamp"], "Ação humana · Em análise", item["note"]) for item in row["interventions"])
    for item in requests:
        events.append((datetime.fromtimestamp(item["created"], UTC).isoformat(), "Intervenção solicitada", item["note"]))
        if item["decision_at"] is not None:
            events.append((datetime.fromtimestamp(item["decision_at"], UTC).isoformat(), item["status"], item["note"]))
    events.sort(key=lambda event: datetime.fromisoformat(event[0]))
    result = [{"Horário": local_time(when), "Evento": label, "Registro": detail} for when, label, detail in events]
    if row["status"] == "Encerrado":
        result.append({"Horário": "—", "Evento": "Encerrado", "Registro": "Horário de encerramento não registrado."})
    return result


def investigation(row, snapshot, store, session, online, public, jobs, requests):
    identifier = row["id"]
    active = row["status"] != "Encerrado"
    st.caption(f"INVESTIGAÇÃO · {identifier}")
    st.subheader(name(row))
    st.caption(f'{row["priority"]} · {row["status"]} · {local_time(row["opened"])}')
    for column, (label, value) in zip(st.columns(3), (
        ("Demanda", row["demand"]), ("Capacidade", row["capacity"]), ("Possível acúmulo", row["excess"]),
    )):
        column.metric(label, value)
    with st.container(border=True):
        st.markdown("**Demanda × capacidade**")
        demand_chart(row)
        st.text(row["diagnosis"])
        st.caption(row["recommendation"])
        catalog = snapshot["catalog"]
        for campaign in row["campaigns"]:
            st.text(campaign_label(campaign, catalog) if campaign in catalog else campaign)
    with st.container(border=True):
        st.subheader("YouFlow Copilot")
        versions = [job for job in jobs if job["kind"] == "alert" and job["target"] == identifier]
        stored = next((job for job in versions if job["answer"]), None)
        if stored:
            copilot_ui.diagnosis(stored)
        else:
            st.info("Nenhum diagnóstico concluído para este alerta.")
        if versions and (not stored or versions[0]["id"] != stored["id"]):
            st.caption(f'Última análise · {versions[0]["error"] or versions[0]["status"]}')
        copilot_ui.analysis_button(store, session, online and active and snapshot.get("copilot", {}).get("enabled", False),
                                   "alert", identifier, "Solicitar diagnóstico", "Explique o alerta com evidências e prepare um rascunho.")
    if active or requests:
        with st.container(border=True):
            st.subheader("Intervenções")
            if active and snapshot["state"]["hour"] < 24:
                copilot_ui.intervention_form(store, session, row["producer"], alert=identifier, online=online, public=public)
            elif active:
                st.caption("A janela de expedição desta rodada terminou.")
            copilot_ui.decisions(store, session, requests, online and active, public)
    st.subheader("Histórico de ações e status")
    st.dataframe(timeline(row, requests), hide_index=True, width="stretch")
    if active and online and not public:
        with st.form(f"incident_review_{identifier}"):
            note = st.text_input("Registro da ação humana")
            if st.form_submit_button("Registrar ação"):
                request(store, "review", alert=identifier, note=note)


def render(snapshot, store, session, online, public, jobs, requests):
    rows = snapshot["alerts"]
    active = [row for row in rows if row["status"] != "Encerrado"]
    metrics = [("Alertas ativos", len(active), "#6C9DD5")]
    metrics.extend((label, sum(row["priority"] == risk for row in active), RISK[risk])
                   for risk, label in (("Crítico", "Críticos"), ("Alto", "Altos"), ("Atenção", "Em atenção")))
    metrics.append(("Encerrados", len(rows) - len(active), "#A3ED09"))
    with st.container(key="incidents"):
        st.markdown(STYLE, unsafe_allow_html=True)
        for column, (label, value, color) in zip(st.columns(5), metrics):
            column.markdown(f'<div class="yf-incident-kpi" style="--accent:{color}">{label}<strong>{value}</strong></div>',
                            unsafe_allow_html=True)
        queue, detail = st.columns([40, 60], gap="large")
        with queue:
            st.subheader("Fila operacional")
            scope = st.radio("Escopo da fila", ["Ativos", "Histórico", "Todos"], horizontal=True, key="incident_scope")
            producers = {row["producer"]: name(row) for row in rows}
            first, second = st.columns(2)
            producer = first.selectbox("Produtor", ["Todos", *sorted(producers)], format_func=lambda key: producers.get(key, key),
                                       key="incident_producer")
            risk = second.selectbox("Gravidade", ["Todas", *RISK], key="incident_risk")
            status = first.selectbox("Status", ["Todos", "Aberto", "Em análise", "Encerrado"], key="incident_status")
            order = second.selectbox("Ordenar por", ["Maior prioridade", "Mais recentes"], key="incident_order")
            visible = scoped_alerts(rows, scope, producer, risk, status, order)
            selected = st.session_state.get("incident_selected")
            if selected is None and visible:
                selected = visible[0]["id"]
                select(selected)
            st.caption(f"{len(visible)} incidentes no recorte")
            with st.container(height=530, border=False):
                if not visible:
                    st.info("Nenhum incidente neste recorte.")
                for row in visible:
                    card(row, selected)
        with detail:
            current = next((row for row in rows if row["id"] == selected), None)
            if current is None:
                st.info("Selecione um incidente para investigar.")
                return
            if all(row["id"] != selected for row in visible):
                st.caption("O incidente selecionado está fora dos filtros atuais.")
            investigation(current, snapshot, store, session, online, public, jobs,
                          [row for row in requests if row["alert"] == selected])
