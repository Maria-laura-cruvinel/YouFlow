"""telas operacionais que consultam dados compartilhados e enviam solicitações de controle do usuário."""

from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from src.simulation.clock import SPEEDS
from src.simulation.scenarios import SCENARIOS

COLORS = {"Crítico": "#FB7185", "Alto": "#FB7185", "Atenção": "#FBBF24", "Normal": "#A3ED09"}
SERIES = ["#A3ED09", "#6C9DD5", "#F1F5F9"]
PRIORITY = {"Crítico": 0, "Alto": 1, "Atenção": 2, "Normal": 3}


def local_time(value):
    # o ambiente Python no Windows pode não ter a base de fusos horários da IANA.
    try:
        local = ZoneInfo("America/Sao_Paulo")
    except ImportError:
        return value
    except KeyError:
        return value
    return datetime.fromisoformat(value).astimezone(local).strftime("%d/%m/%Y %H:%M:%S")


def request(store, action, **payload):
    try:
        store.result(store.submit(action, **payload))
    except (TimeoutError, ValueError) as error:
        st.error(str(error))
    else:
        st.rerun()


def chart(frame, x, y, title, *, bar=False, bounds=False):
    if frame.empty:
        return
    if bar:
        fig = px.bar(frame, x=x, y=y, color="Método", barmode="group", color_discrete_sequence=SERIES)
    else:
        fig = px.line(frame, x=x, y=y, markers=True, color_discrete_sequence=SERIES)
    if bounds and frame["P10"].notna().any():
        fig.add_trace(go.Scatter(x=frame[x], y=frame["P10"], mode="lines", line={"width": 0},
                                 name="P10", showlegend=False, hovertemplate="P10: %{y}<extra></extra>"))
        fig.add_trace(go.Scatter(x=frame[x], y=frame["P90"], mode="lines", line={"width": 0},
                                 name="Faixa P10–P90", fill="tonexty", fillcolor="rgba(108,157,213,.24)",
                                 hovertemplate="P90: %{y}<extra></extra>"))
    fig.update_layout(title=title, height=320, paper_bgcolor="#15243A", plot_bgcolor="#15243A",
                      font_color="#F1F5F9", margin={"l": 15, "r": 15, "t": 55, "b": 15},
                      legend_title_text="", legend={"orientation": "h"},
                      xaxis={"gridcolor": "#293C55"}, yaxis={"gridcolor": "#293C55", "rangemode": "tozero"})
    st.plotly_chart(fig, use_container_width=True)


def latest(state):
    return {point["producer"]: point for point in state["snapshots"]}


def campaign_label(key, catalog):
    item = catalog[key]
    return f'{key} · {item["creator"]["name"]} · {item.get("product_name") or item["product"]}'


def sum_bound(points, key):
    values = [point.get(key) for point in points]
    return sum(values) if all(value is not None for value in values) else None


def operational_rows(state, points):
    rows = []
    for producer, point in points.items():
        demand = point["demand"]
        capacity = point["capacity"]
        rows.append({
            "Produtor": producer, "Risco": point["risk"], "Demanda projetada": demand, "Capacidade restante": capacity,
            "Possível acúmulo": point["excess"], "Pendentes": point["operations"]["pending"],
            "Despachos": point["operations"]["dispatched"], "Utilização projetada": f"{demand / capacity:.0%}" if capacity else "—",
            "Vagas no plano": sum(state["plans"][producer]),
        })
    return sorted(rows, key=lambda row: (PRIORITY[row["Risco"]], -row["Possível acúmulo"], row["Produtor"]))


def overview(snapshot, points, campaigns):
    state = snapshot["state"]
    rows = operational_rows(state, points)
    values = list(points.values())
    active = state["hour"] < 24
    metrics = [
        ("Produtores monitorados", len(points)),
        ("Creators ativos", len({item["creator"]["name"] for item in campaigns.values()}) if active else 0),
        ("Campanhas ativas", len(campaigns) if active else 0),
        ("Visualizações", sum(point["traffic"]["views"] for point in values)),
        ("Cliques", sum(point["traffic"]["clicks"] for point in values)),
        ("Vendas realizadas", sum(point["traffic"]["sales"] for point in values)),
        ("Novos pedidos previstos", sum(point["future"] for point in values)),
        ("Capacidade restante", sum(point["capacity"] for point in values)),
        ("Produtores em risco", sum(row["Risco"] != "Normal" for row in rows)),
        ("Possível acúmulo", sum(row["Possível acúmulo"] for row in rows)),
    ]
    for start in (0, 5):
        for col, (label, value) in zip(st.columns(5), metrics[start:start + 5]):
            col.metric(label, value)
    series = defaultdict(dict)
    for point in state["snapshots"]:
        if point["producer"] in points:
            series[point["hour"]][point["producer"]] = point
    probabilistic = any(sum_bound(current.values(), "p10") is not None for current in series.values())
    forecast_label = "Soma dos P50" if probabilistic else "Previsão"
    frame = pd.DataFrame([
        {"Hora virtual": hour, forecast_label: sum(p["future"] for p in current.values()),
         "P10": sum_bound(current.values(), "p10"), "P90": sum_bound(current.values(), "p90"),
         "Vendas": sum(p["traffic"]["sales"] for p in current.values()),
         "Capacidade": sum(p["capacity"] for p in current.values())}
        for hour, current in series.items()
    ])
    chart(frame, "Hora virtual", [forecast_label, "Vendas", "Capacidade"], "Evolução operacional", bounds=True)
    if probabilistic:
        low, high = frame.iloc[-1][["P10", "P90"]]
        st.caption(f"Faixa de pedidos futuros: {low:,.0f}–{high:,.0f}. "
                   "Os limites somam os quantis das campanhas. A cobertura foi medida por campanha.")
    st.subheader("Prioridade operacional")
    for row in rows:
        st.markdown(
            f'<span style="color:{COLORS[row["Risco"]]}"><strong>{row["Produtor"]} · {row["Risco"]}</strong></span>'
            f' &nbsp; {row["Demanda projetada"]} pedidos projetados · '
            f'{row["Capacidade restante"]} vagas · {row["Possível acúmulo"]} em possível acúmulo',
            unsafe_allow_html=True,
        )
    st.subheader("Eventos recentes")
    entities = set(points) | {f'{item["creator"]["name"]} · {key}' for key, item in campaigns.items()}
    recent = [
        {"Hora": event["hour"], "Evento": event["kind"], "Responsável": event["entity"],
         "Descrição": event["detail"], "Prioridade": event["priority"]}
        for event in reversed(state["feed"])
        if entities.intersection(event["entity"].split(", "))
    ][:30]
    st.dataframe(pd.DataFrame(recent), hide_index=True, use_container_width=True)


def campaign_views(page, state, campaigns):
    forecasts = {entry["campaign"]: entry for entry in state["inferences"]}
    history = state["traffic_history"]
    rows = []
    for key, item in campaigns.items():
        profile, traffic = item["creator"], state["traffic"][key]
        increments = [points[key]["clicks"] for points in history[-3:]]
        accelerated = len(increments) == 3 and increments[2] - increments[1] > increments[1] - increments[0]
        rows.append({
            "Campanha": key, "Creator": profile["name"], "Código do creator": item.get("creator_id", profile["name"]),
            "Produtor": item["producer"], "Produto": item.get("product_name") or item["product"],
            "Código do produto": item["product"],
            "Alcance histórico": profile["reach"], "Engajamento histórico": profile["engagement"],
            "Visualizações": traffic["views"], "Cliques": traffic["clicks"], "Vendas observadas": traffic["sales"],
            "Novos pedidos previstos": forecasts[key]["future"], "Previsão total": forecasts[key]["total"],
            "Tráfego": "Em aceleração" if accelerated else "—",
        })
    if not rows:
        st.info("Nenhuma campanha no recorte atual.")
        return
    if page == "Creators":
        creator = st.selectbox("Creator", ["Todos", *sorted({row["Creator"] for row in rows})], key="ops_creator")
        rows = [row for row in rows if creator in ("Todos", row["Creator"])]
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True,
                 column_config={"Engajamento histórico": st.column_config.NumberColumn(format="percent")})
    if any(row["Tráfego"] == "Em aceleração" for row in rows):
        st.warning("Em aceleração · Mais cliques na última hora do que na hora anterior.")
    keys = [row["Campanha"] for row in rows]
    selected = st.selectbox("Campanha para acompanhar", keys, key="ops_campaign_chart",
                            format_func=lambda key: campaign_label(key, campaigns))
    series = pd.DataFrame([
        {"Hora virtual": hour, "Visualizações": entry[selected]["views"], "Cliques": entry[selected]["clicks"],
         "Vendas": entry[selected]["sales"]}
        for hour, entry in enumerate(history)
    ])
    chart(series, "Hora virtual", ["Cliques", "Vendas"], f"Tráfego e vendas · {selected}")
    if page == "Previsões":
        center = "P50" if any(entry.get("p10") is not None for entry in forecasts.values()) else "Novos pedidos previstos"
        all_inferences = [
            {"Hora virtual": entry["hour"], "Campanha": entry["campaign"], "Modelo": entry["model"],
             "P10": entry.get("p10"), center: entry["future"], "P90": entry.get("p90"),
             "Previsão total": entry["total"]}
            for entry in state["inferences"] if entry["campaign"] in keys
        ]
        chart(pd.DataFrame([row for row in all_inferences if row["Campanha"] == selected]),
              "Hora virtual", [center, "Previsão total"], f"Histórico de inferências · {selected}", bounds=True)
        st.dataframe(pd.DataFrame(all_inferences[::-1]), hide_index=True, use_container_width=True)


def producer_view(state, points, campaigns):
    rows = operational_rows(state, points)
    for row in rows:
        row["Campanhas"] = " | ".join(campaign_label(key, campaigns) for key, item in campaigns.items()
                                     if item["producer"] == row["Produtor"])
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    producer = st.selectbox("Expedição por hora virtual", list(points))
    if producer:
        series = pd.DataFrame([
            {"Hora virtual": point["hour"], "Capacidade restante": point["capacity"],
             "Pedidos pendentes": point["operations"]["pending"], "Despachos acumulados": point["operations"]["dispatched"]}
            for point in state["snapshots"] if point["producer"] == producer
        ])
        chart(series, "Hora virtual", ["Capacidade restante", "Pedidos pendentes", "Despachos acumulados"], producer)


def alerts_view(snapshot, store, online, producer):
    alerts = [row for row in snapshot["alerts"] if producer in ("Todos", row["producer"])]
    if not alerts:
        st.success("Nenhum alerta neste recorte.")
        return
    alerts.sort(key=lambda row: (row["status"] == "Encerrado", PRIORITY[row["priority"]], row["id"]))
    for row in alerts:
        with st.expander(f'{row["id"]} · {row["producer"]} · {row["priority"]} · {row["status"]}'):
            st.caption(f'Abertura · {local_time(row["opened"])} · Hora virtual {row["hour"]:02d}')
            for col, (label, key) in zip(st.columns(3), (
                ("Demanda restante", "demand"), ("Capacidade restante", "capacity"), ("Possível acúmulo", "excess")
            )):
                col.metric(label, row[key])
            st.write("Campanhas associadas · " + " | ".join(
                campaign_label(key, snapshot["catalog"]) if key in snapshot["catalog"] else key
                for key in row["campaigns"]
            ))
            st.write(row["diagnosis"])
            st.write(row["recommendation"])
            if row["interventions"]:
                st.dataframe(pd.DataFrame([
                    {"Horário": local_time(item["timestamp"]), "Hora virtual": item["hour"],
                     "Registro": item["note"], "Vagas adicionais por hora": item["extra"]}
                    for item in row["interventions"]
                ]), hide_index=True, use_container_width=True)
            if online and row["status"] != "Encerrado":
                with st.form(f'alert_{row["id"]}'):
                    note = st.text_input("Registro da ação humana")
                    if st.form_submit_button("Registrar ação"):
                        request(store, "review", alert=row["id"], note=note)


def simulation_controls(snapshot, store, online):
    state = snapshot["state"]
    st.caption(f'{state["scenario"]} · Hora {state["hour"]:02d}/24 · {snapshot["speed"]}')
    scenario = st.selectbox("Cenário da próxima rodada", SCENARIOS, index=SCENARIOS.index(state["scenario"]))
    labels = {"Operação normal": "normal", "Viralização": "viral", "Baixa conversão": "low_conversion"}
    catalog = {key: item for key, item in snapshot["catalog"].items()
               if scenario not in labels or item["scenario"] == labels[scenario]}
    if scenario == "Demonstração YouFlow":
        catalog = {key: item for key, item in catalog.items() if key == "CA01"}
    producers = sorted({item["producer"] for item in catalog.values()})
    producer = st.selectbox("Produtor da próxima rodada", ["Todos", *producers])
    catalog = {key: item for key, item in catalog.items() if producer in ("Todos", item["producer"])}
    available = sorted({item["creator"]["name"] for item in catalog.values()})
    creators = st.multiselect("Creators", available, default=available, key=f"lab_creators_{scenario}_{producer}")
    keys = [key for key, item in catalog.items() if item["creator"]["name"] in creators]
    campaigns = st.multiselect("Campanhas", keys, default=keys, key=f"lab_campaigns_{scenario}_{producer}_{creators}",
                               format_func=lambda key: campaign_label(key, catalog))
    speeds = list(SPEEDS)
    speed = st.selectbox("Velocidade", speeds, index=speeds.index(snapshot["speed"]),
                         format_func=lambda key: f"{key} · {SPEEDS[key]} s por hora virtual")
    if speed != snapshot["speed"] and online and st.button("Aplicar velocidade"):
        request(store, "speed", speed=speed)
    cols = st.columns(4)
    if cols[0].button("Iniciar", type="primary", disabled=not online or not campaigns):
        request(store, "start", scenario=scenario, campaigns=campaigns)
    if cols[1].button("Pausar" if snapshot["running"] else "Continuar", disabled=not online or state["hour"] == 24):
        request(store, "pause" if snapshot["running"] else "resume")
    if cols[2].button("Avançar 1 hora", disabled=not online or state["hour"] == 24):
        request(store, "advance", hour=state["hour"])
    if cols[3].button("Reiniciar", disabled=not online):
        request(store, "reset")


def performance(metrics):
    stages = {"before": "Pré-campanha", "during": "Durante a campanha"}
    if isinstance(metrics, dict):
        optimized_performance(metrics, stages)
        return
    for cohort, title in (("validation", "Validação · seleção por estágio"), ("test", "Teste final · comparação")):
        frame = pd.DataFrame([
            {"Estágio": stages[row["stage"]], "Método": method, "MAE (pedidos)": error}
            for row in metrics for method, error in row[cohort].items()
        ])
        chart(frame, "Estágio", "MAE (pedidos)", title, bar=True)
    for row in metrics:
        st.write(f'**{stages[row["stage"]]}** · Menor MAE na validação: {row["selected"]}.')
    st.caption("MAE = erro absoluto médio em pedidos futuros. A comparação experimental usa campanhas sintéticas e o replay usa o Random Forest existente.")


def optimized_performance(report, stages):
    stage = st.selectbox("Estágio", list(stages), format_func=stages.get)
    result = report["stages"][stage]
    st.write(f'**Selecionado por MAE de validação** · {result["winner"]}')
    comparison = {"mae": "MAE (pedidos)", "rmse": "RMSE (pedidos)", "wape": "WAPE (%)"}
    cohort = st.selectbox("Partição", ["validation", "test"],
                          format_func={"validation": "Validação", "test": "Teste final"}.get)
    metric = st.selectbox("Métrica", list(comparison), format_func=comparison.get)
    group = st.selectbox("Cenário", ["Todos", "Normal", "Viral", "Baixa conversão"]) if cohort == "test" else "Todos"
    frame = []
    for row in result["candidates"]:
        difference = row[cohort] if group == "Todos" else row["scenarios"][group]
        value = difference[metric]
        frame.append({"Método": row["family"], "Configuração": row["name"],
                      comparison[metric]: value * 100 if metric == "wape" and value is not None else value})
    chart(pd.DataFrame(frame), "Configuração", comparison[metric], "Comparação dos modelos", bar=True)
    with st.expander("Tempo e memória"):
        st.dataframe(pd.DataFrame([
            {"Método": row["name"], "Busca e treino (s)": row["train_seconds"],
             "Inferência em lote (µs por registro)": row["batch_ms_per_record"] * 1000,
             "Pico adicional de RSS (MiB)": row["peak_rss_delta_mib"], "Modelo serializado (KiB)": row["model_kib"]}
            for row in result["candidates"]
        ]), hide_index=True)
    quality = result["coverage"]
    st.subheader("Calibração probabilística no teste")
    st.dataframe(pd.DataFrame([{
        "Cobertura P10–P90": quality["coverage_80"], "Observações ≤ P10": quality["at_or_below_p10"],
        "Observações ≤ P50": quality["at_or_below_p50"], "Observações ≤ P90": quality["at_or_below_p90"],
        "Amplitude média (pedidos)": quality["width"], "MAE do P50": quality["p50_mae"],
    }]), hide_index=True, column_config={
        key: st.column_config.NumberColumn(format="percent")
        for key in ("Cobertura P10–P90", "Observações ≤ P10", "Observações ≤ P50", "Observações ≤ P90")
    })
    alerts = report["alerts"]
    st.subheader("Alertas no teste operacional sintético")
    frame = pd.DataFrame([{
        "Precisão": alerts["precision"], "Recall": alerts["recall"], "Antecedência mediana (h)": alerts["median_lead_hours"],
        "Alertas corretos": alerts["true_positives"], "Alertas emitidos": alerts["alerts"],
        "Sobrecargas observadas": alerts["overloads"], "Produtores simulados": alerts["producers"],
    }])
    st.dataframe(frame, hide_index=True, column_config={
        key: st.column_config.NumberColumn(format="percent") for key in ("Precisão", "Recall")
    })
    st.caption("Alerta de sobrecarga: demanda projetada acima da capacidade restante. "
               "Antecedência: diferença entre o primeiro alerta e a primeira sobrecarga observada.")
