"""análise manual de cenários, disponível no laboratório."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from simulation import risk_status


def render_manual(predict):
    st.caption("Campanhas sincronizadas · Horizonte até 24 horas")
    first, second, third = st.columns(3)
    hour = first.select_slider("Horas decorridas", [0, 1, 3, 6, 12, 18, 24])
    count = second.number_input("Creators ativos", 1, 5, 2)
    capacity = third.number_input("Capacidade restante", 0, 100000, 150)
    backlog = first.number_input("Pedidos pendentes", 0, 100000, 30)
    other = second.number_input("Demanda de outros canais", 0, 100000, 0)
    inputs = st.session_state.setdefault("manual_inputs", [
        {"reach": 50000, "eng": 6., "ctr": 2., "conv": 5., "clicks": 500, "sales": 25} for _ in range(5)
    ])
    rows = []
    for index, item in enumerate(inputs[:count]):
        with st.expander(f"Creator {index + 1}"):
            a, b, c = st.columns(3)
            item["reach"] = a.number_input("Alcance esperado", 5000, 180000, item["reach"], step=1000, key=f"r{index}")
            item["eng"] = b.slider("Engajamento histórico (%)", 1.5, 12., item["eng"], key=f"e{index}")
            item["ctr"] = c.slider("CTR histórico (%)", .5, 4.5, item["ctr"], key=f"t{index}")
            item["conv"] = a.slider("Conversão histórica (%)", 1.5, 9., item["conv"], key=f"v{index}")
            clicks = sales = 0
            if hour:
                clicks = item["clicks"] = b.number_input("Cliques observados", 0, 100000, item["clicks"], key=f"c{index}")
                sales = item["sales"] = c.number_input("Vendas observadas", 0, clicks, min(item["sales"], clicks),
                                                       key=f"s{index}_{clicks}")
            future = 0 if hour == 24 else predict(item["reach"], item["eng"] / 100, item["ctr"] / 100,
                                                   item["conv"] / 100, hour, clicks, sales)
        rows.append({"Creator": f"Creator {index + 1}", "Vendas observadas": sales,
                     "Novos pedidos previstos": future, "Total da campanha": sales + future})
    demand = backlog + other + sum(row["Novos pedidos previstos"] for row in rows)
    excess = max(0, demand - capacity)
    for column, (label, value) in zip(st.columns(3), (
        ("Demanda restante", demand), ("Capacidade restante", capacity), ("Possível acúmulo", excess)
    )):
        column.metric(label, value)
    risk = risk_status(demand, capacity)
    if excess:
        st.error(f"{risk} · {excess} pedidos acima da capacidade.")
    elif risk == "Atenção":
        st.warning("Atenção · Capacidade próxima do limite.")
    else:
        st.success("Operação dentro da capacidade projetada.")
    chart = go.Figure(go.Bar(x=["Demanda", "Capacidade"], y=[demand, capacity],
                             marker_color=["#A3ED09", "#6C9DD5"]))
    chart.update_layout(height=275, paper_bgcolor="#15243A", plot_bgcolor="#15243A", font_color="#F1F5F9")
    st.plotly_chart(chart, use_container_width=True)
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.caption("Inclua as vendas observadas somente se ainda estiverem na fila de pedidos pendentes.")
