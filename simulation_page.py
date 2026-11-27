"""controles e histórico do simulador de campanhas no Streamlit."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from simulation import (
    HORIZON,
    PRODUCERS,
    SCENARIOS,
    Creator,
    CreatorProgress,
    Event,
    Simulation,
    Snapshot,
)

STATE = "campaign_simulation"


def _restore(payload):
    producer = next(item for item in PRODUCERS if item.name == payload["producer"]["name"])
    creators = tuple(
        CreatorProgress(Creator(**item["profile"]), item["clicks"], item["sales"], item["predicted"])
        for item in payload["creators"]
    )
    return Simulation(producer, payload["scenario"], payload["seed"], creators, payload["hourly_capacity"],
                      payload["dispatched"], tuple(Snapshot(**item) for item in payload["history"]),
                      tuple(Event(**item) for item in payload["events"]))


def render_simulator(send) -> None:
    state = st.session_state.get(STATE)
    if state is None:
        producer_name = st.selectbox("Produtor", [producer.name for producer in PRODUCERS])
        producer = next(producer for producer in PRODUCERS if producer.name == producer_name)
        names = [creator.name for creator in producer.creators]
        selected = st.multiselect("Creators associados", names, default=names[:2],
                                  key=f"sim_creators_{producer_name}")
        scenario = st.selectbox("Cenário sintético", SCENARIOS)
        st.caption(f"{producer.initial_backlog} pedidos pendentes · "
                   f"{producer.hourly_capacity} despachos disponíveis por hora")
        if st.button("Iniciar campanha de 24 horas", type="primary", disabled=not selected):
            st.session_state[STATE] = _restore(send("start", producer=producer.name, creators=selected, scenario=scenario))
            st.rerun()
        return

    st.write(f"**{state.producer.name}** · {state.scenario} · Hora {state.current.hour:02d}/{HORIZON}")
    controls, intervention = st.columns(2)
    with controls:
        if st.button("Reiniciar simulação"):
            send("reset")
            del st.session_state[STATE]
            st.rerun()
        if st.button("Avançar 1 hora", key="generated_advance", type="primary", disabled=state.current.hour == HORIZON):
            st.session_state[STATE] = _restore(send("advance", hour=state.current.hour))
            st.rerun()
    with intervention, st.form("sim_capacity"):
        extra = st.number_input("Despachos adicionais por hora", min_value=1, value=5,
                                disabled=state.current.hour == HORIZON)
        if st.form_submit_button("Aumentar capacidade", disabled=state.current.hour == HORIZON):
            state = st.session_state[STATE] = _restore(send("intervene", extra=extra))

    snapshot = state.current
    metrics = {
        "Novos pedidos previstos": snapshot.future,
        "Pedidos pendentes": snapshot.backlog,
        "Demanda restante": snapshot.demand,
        "Capacidade restante": snapshot.capacity,
        "Possível acúmulo": snapshot.excess,
    }
    for col, (label, value) in zip(st.columns(len(metrics)), metrics.items()):
        col.metric(label, value)
    if snapshot.hour == HORIZON:
        st.info(f"Campanha encerrada · {snapshot.backlog} pedidos pendentes no fechamento.")
    elif snapshot.excess:
        st.error(f"{snapshot.status} · {snapshot.excess} pedidos acima da capacidade projetada.")
    elif snapshot.status == "Atenção":
        st.warning("Atenção · Capacidade próxima do limite.")
    else:
        st.success("Operação dentro da capacidade projetada.")
    st.caption(f"{state.hourly_capacity} despachos disponíveis por hora · "
               f"{state.dispatched} despachos acumulados · Horizonte comum até a hora 24")

    st.subheader("Evolução da previsão e da capacidade")
    series = (
        ("Novos pedidos previstos", "future", "#a3ed09"),
        ("Demanda restante", "demand", "#dbe5f2"),
        ("Capacidade restante", "capacity", "#6c9dd5"),
    )
    fig = go.Figure()
    for label, field, color in series:
        fig.add_scatter(x=[point.hour for point in state.history],
                        y=[getattr(point, field) for point in state.history],
                        mode="lines+markers", name=label, line={"color": color})
    fig.update_layout(paper_bgcolor="#15243a", plot_bgcolor="#15243a", font_color="#dbe5f2",
                      height=330, margin={"l": 16, "r": 16, "t": 16, "b": 16},
                      legend={"orientation": "h"},
                      xaxis={"title": "Hora virtual", "range": [-.3, 24.3], "dtick": 3, "gridcolor": "#293c55"},
                      yaxis={"title": "Pedidos / despachos", "rangemode": "tozero", "gridcolor": "#293c55"})
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("Desempenho dos creators")
    st.dataframe(pd.DataFrame([
        {"Creator": creator.profile.name, "Cliques": creator.clicks, "Vendas": creator.sales,
         "Novos pedidos previstos": creator.predicted, "Total da campanha": creator.sales + creator.predicted}
        for creator in state.creators
    ]), hide_index=True, use_container_width=True)
    st.subheader("Linha do tempo")
    st.dataframe(pd.DataFrame([
        {"Hora": f"{event.hour:02d}h", "Evento": event.kind, "Detalhes": event.detail}
        for event in reversed(state.events)
    ]), hide_index=True, use_container_width=True)
