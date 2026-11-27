"""reproduz uma hora de cada vez e calcula previsões com as observações disponíveis até aquele momento."""

from dataclasses import dataclass, replace

from simulation import HORIZON, Forecast, risk_status

from .events import Dataset
from .scenarios import SCENARIOS, matches, planned_slots


@dataclass(frozen=True)
class Inference:
    hour: int
    campaign: str
    model: str
    future: int
    total: int
    p10: int | None = None
    p90: int | None = None


@dataclass(frozen=True)
class FeedEvent:
    hour: int
    kind: str
    entity: str
    detail: str
    priority: str = "Informativa"


@dataclass(frozen=True)
class Traffic:
    views: int = 0
    clicks: int = 0
    sales: int = 0


@dataclass(frozen=True)
class Operation:
    pending: int
    dispatched: int = 0
    external: int = 0


@dataclass(frozen=True)
class ProducerSnapshot:
    hour: int
    producer: str
    traffic: Traffic
    operations: Operation
    future: int
    external_future: int
    capacity: int
    p10: int | None = None
    p90: int | None = None

    @property
    def demand(self) -> int:
        return self.operations.pending + self.future + self.external_future

    @property
    def risk(self) -> str:
        return risk_status(self.demand, self.capacity)

    @property
    def excess(self) -> int:
        return max(0, self.demand - self.capacity)


@dataclass(frozen=True)
class Replay:
    hour: int
    scenario: str
    traffic: dict[str, Traffic]
    operations: dict[str, Operation]
    plans: dict[str, tuple[int, ...]]
    snapshots: tuple[ProducerSnapshot, ...] = ()
    inferences: tuple[Inference, ...] = ()
    feed: tuple[FeedEvent, ...] = ()
    traffic_history: tuple[dict[str, Traffic], ...] = ()


def _publish(
    state: Replay, data: Dataset, events: list[FeedEvent],
    predictions: tuple[Inference, ...],
) -> Replay:
    previous = {snapshot.producer: snapshot for snapshot in state.snapshots}
    snapshots = []
    for producer, operation in state.operations.items():
        campaigns = [key for key in state.traffic if data.campaigns[key].producer == producer]
        traffic = Traffic(
            sum(state.traffic[key].views for key in campaigns),
            sum(state.traffic[key].clicks for key in campaigns),
            sum(state.traffic[key].sales for key in campaigns),
        )
        forecasts = [item for item in predictions if item.campaign in campaigns]
        future = sum(item.future for item in forecasts)
        has_bounds = all(item.p10 is not None and item.p90 is not None for item in forecasts)
        external_future = round(operation.external / state.hour * (HORIZON - state.hour)) if state.hour else 0
        point = ProducerSnapshot(state.hour, producer, traffic, operation, future, external_future,
                                 sum(state.plans[producer][state.hour:]),
                                 sum(item.p10 for item in forecasts) if has_bounds else None,
                                 sum(item.p90 for item in forecasts) if has_bounds else None)
        snapshots.append(point)
        old = previous.get(producer)
        if point.risk != (old.risk if old else "Normal"):
            kind = "Risco normalizado" if point.risk == "Normal" else "Alerta de capacidade"
            events.append(FeedEvent(state.hour, kind, producer,
                                    f"Demanda {point.demand} · Capacidade {point.capacity} · "
                                    f"Possível acúmulo {point.excess}.", point.risk))
    return replace(state, snapshots=state.snapshots + tuple(snapshots), feed=state.feed + tuple(events))


def _forecast(
    state: Replay, data: Dataset, events: list[FeedEvent], predict: Forecast
) -> Replay:
    inferences = []
    for key, traffic in state.traffic.items():
        campaign = data.campaigns[key]
        profile = campaign.creator
        inputs = (profile.reach, profile.engagement, profile.ctr, profile.conversion,
                  state.hour, traffic.clicks, traffic.sales)
        low = high = None
        interval = getattr(type(predict), "interval", None)
        if interval is not None:
            history = tuple((point[key].clicks, point[key].sales) for point in state.traffic_history[-8:])
            low, future, high, model = interval(predict, *inputs, history=history)
        elif state.hour < HORIZON:
            future = max(0, predict(*inputs))
            model = "Random Forest pré-campanha" if state.hour == 0 else "Random Forest em andamento"
        else:
            future = 0
            model = "Horizonte encerrado"
        inferences.append(Inference(state.hour, key, model, future, traffic.sales + future, low, high))

    events.append(FeedEvent(state.hour, "Previsão atualizada" if state.hour < HORIZON else "Encerramento",
                            ", ".join(state.operations),
                            f"{len(inferences)} campanhas · {sum(item.future for item in inferences)} pedidos futuros."))
    updated = replace(state, inferences=state.inferences + tuple(inferences),
                      traffic_history=state.traffic_history + (state.traffic,))
    return _publish(updated, data, events, tuple(inferences))


def start_replay(
    data: Dataset, producers: tuple[str, ...], campaigns: tuple[str, ...],
    scenario: str, predict: Forecast,
) -> Replay:
    if not producers or not campaigns or scenario not in SCENARIOS:
        raise ValueError("Selecione produtor, campanha e cenário válidos.")
    if any(data.campaigns[key].producer not in producers or not matches(data.campaigns[key], scenario)
           for key in campaigns):
        raise ValueError("Campanha incompatível com a seleção.")
    operations = {producer: Operation(data.backlogs[producer]) for producer in producers}
    plans = {producer: planned_slots(data.capacity_plan[producer], scenario) for producer in producers}
    state = Replay(0, scenario, dict.fromkeys(campaigns, Traffic()), operations, plans)
    state = _forecast(state, data, [FeedEvent(0, "Início do replay", ", ".join(producers), scenario)], predict)
    if scenario == "Intervenção preventiva":
        for producer in producers:
            state = intervene(state, producer, 3, data)
    return state


def advance_replay(state: Replay, expected_hour: int, data: Dataset, predict: Forecast) -> Replay:
    if state.hour != expected_hour or state.hour >= HORIZON:
        return state
    hour = state.hour + 1
    traffic = state.traffic.copy()
    sales = dict.fromkeys(state.operations, 0)
    events = []
    for event in data.campaign_events.get(hour, ()):
        if event.campaign not in traffic:
            continue
        before = traffic[event.campaign]
        traffic[event.campaign] = Traffic(before.views + event.views, before.clicks + event.clicks,
                                          before.sales + event.sales)
        campaign = data.campaigns[event.campaign]
        sales[campaign.producer] += event.sales
        events.append(FeedEvent(hour, "Atividade de campanha", f"{campaign.creator.name} · {campaign.id}",
                                f"+{event.views} visualizações · +{event.clicks} cliques · +{event.sales} vendas."))

    operations = state.operations.copy()
    for event in data.producer_events.get(hour, ()):
        if event.producer not in operations:
            continue
        before = operations[event.producer]
        pending = before.pending + sales[event.producer] + event.external
        slots = state.plans[event.producer][hour - 1]
        dispatched = min(pending, slots)
        operations[event.producer] = Operation(pending - dispatched, before.dispatched + dispatched,
                                               before.external + event.external)
        events.append(FeedEvent(hour, "Operação de expedição", event.producer,
                                f"{dispatched}/{slots} vagas utilizadas · +{event.external} pedidos externos "
                                f"· {pending - dispatched} pendentes."))
    return _forecast(replace(state, hour=hour, traffic=traffic, operations=operations), data, events, predict)


def intervene(state: Replay, producer: str, extra: int, data: Dataset) -> Replay:
    if state.hour >= HORIZON:
        return state
    if extra <= 0:
        raise ValueError("As vagas adicionais devem ser positivas.")
    plan = state.plans[producer]
    plans = {**state.plans, producer: plan[:state.hour] + tuple(slots + extra for slots in plan[state.hour:])}
    events = [FeedEvent(state.hour, "Intervenção operacional", producer,
                        f"+{extra} vagas por hora da hora {state.hour + 1} à hora 24.")]
    latest = tuple(item for item in state.inferences if item.hour == state.hour)
    return _publish(replace(state, plans=plans), data, events, latest)
