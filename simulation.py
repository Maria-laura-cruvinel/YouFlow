"""eventos sintéticos por hora e controle operacional de uma campanha de 24 horas."""

from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np

HORIZON = 24
Forecast = Callable[[int, float, float, float, int, int, int], int]


@dataclass(frozen=True)
class Creator:
    name: str
    reach: int
    engagement: float
    ctr: float
    conversion: float


@dataclass(frozen=True)
class Producer:
    name: str
    hourly_capacity: int
    initial_backlog: int
    creators: tuple[Creator, ...]


PRODUCERS = (
    Producer("Aurora Casa", 7, 18, (
        Creator("Lia Costa", 56000, .065, .023, .046),
        Creator("Rafa Luz", 39000, .051, .019, .053),
        Creator("Nina Vale", 48000, .074, .029, .039),
    )),
    Producer("Estúdio Horizonte", 10, 25, (
        Creator("Bia Monte", 76000, .082, .027, .052),
        Creator("Theo Prado", 51000, .057, .022, .061),
        Creator("Dani Mar", 43000, .061, .018, .048),
    )),
)
SCENARIOS = {
    "Normal": (1.0, 1.0),
    "Viral": (3.5, 1.0),
    "Baixa conversão": (1.0, .18),
}


def risk_status(demand: int, capacity: int) -> str:
    if capacity == 0:
        return "Crítico" if demand else "Normal"
    ratio = demand / capacity
    if ratio > 1.3:
        return "Crítico"
    if ratio > 1:
        return "Alto"
    return "Atenção" if ratio >= .8 else "Normal"


@dataclass(frozen=True)
class CreatorProgress:
    profile: Creator
    clicks: int = 0
    sales: int = 0
    predicted: int = 0


@dataclass(frozen=True)
class Snapshot:
    hour: int
    future: int
    backlog: int
    capacity: int

    @property
    def demand(self) -> int:
        return self.backlog + self.future

    @property
    def excess(self) -> int:
        return max(0, self.demand - self.capacity)

    @property
    def status(self) -> str:
        return risk_status(self.demand, self.capacity)


@dataclass(frozen=True)
class Event:
    id: int
    hour: int
    kind: str
    detail: str


@dataclass(frozen=True)
class Simulation:
    producer: Producer
    scenario: str
    seed: int
    creators: tuple[CreatorProgress, ...]
    hourly_capacity: int
    dispatched: int
    history: tuple[Snapshot, ...]
    events: tuple[Event, ...]

    @property
    def current(self) -> Snapshot:
        return self.history[-1]


def _forecast(
    creators: tuple[CreatorProgress, ...], hour: int, predict: Forecast
) -> tuple[CreatorProgress, ...]:
    return tuple(
        replace(creator, predicted=0 if hour == HORIZON else predict(
            creator.profile.reach, creator.profile.engagement, creator.profile.ctr,
            creator.profile.conversion, hour, creator.clicks, creator.sales,
        ))
        for creator in creators
    )


def _record(
    state: Simulation, hour: int, backlog: int, kind: str, detail: str
) -> Simulation:
    snapshot = Snapshot(hour, sum(c.predicted for c in state.creators),
                        backlog, state.hourly_capacity * (HORIZON - hour))
    previous_status = state.current.status if state.history else "Normal"
    events = state.events + (Event(len(state.events) + 1, hour, kind, detail),)
    if snapshot.status != previous_status:
        event_kind = "Alerta normalizado" if snapshot.status == "Normal" else "Alerta"
        events += (Event(
            len(events) + 1, hour, event_kind,
            f"{snapshot.status} · Demanda {snapshot.demand} / capacidade "
            f"{snapshot.capacity} · {snapshot.excess} acima da capacidade.",
        ),)
    if hour == HORIZON:
        events += (Event(len(events) + 1, hour, "Encerramento",
                         f"{backlog} pedidos pendentes ao fim das 24 horas."),)
    return replace(state, history=state.history + (snapshot,), events=events)


def start(
    producer: Producer, creators: tuple[Creator, ...], scenario: str,
    seed: int, predict: Forecast,
) -> Simulation:
    if not creators or len(set(creators)) != len(creators) or any(
        creator not in producer.creators for creator in creators
    ):
        raise ValueError("Selecione creators distintos associados ao produtor.")
    if scenario not in SCENARIOS:
        raise ValueError("Cenário desconhecido.")
    progress = _forecast(tuple(CreatorProgress(creator) for creator in creators), 0, predict)
    state = Simulation(producer, scenario, seed, progress, producer.hourly_capacity, 0, (), ())
    return _record(state, 0, producer.initial_backlog, "Início",
                   f"{producer.name} · {scenario} · {len(creators)} creators.")


def advance(state: Simulation, expected_hour: int, predict: Forecast) -> Simulation:
    if state.current.hour != expected_hour or expected_hour >= HORIZON:
        return state
    hour = expected_hour + 1
    rng = np.random.default_rng([state.seed, hour])
    traffic, conversion = SCENARIOS[state.scenario]
    hourly_weight = (49 - hour) / 876  # os pesos de 48 a 25 somam 876.
    creators = []
    new_clicks = new_sales = 0
    for progress in state.creators:
        profile = progress.profile
        expected_clicks = profile.reach * profile.ctr * (.65 + 5 * profile.engagement)
        clicks = int(rng.poisson(expected_clicks * hourly_weight * traffic))
        sales = int(rng.binomial(clicks, profile.conversion * conversion))
        new_clicks += clicks
        new_sales += sales
        creators.append(replace(progress, clicks=progress.clicks + clicks, sales=progress.sales + sales))

    pending = state.current.backlog + new_sales
    dispatched = min(pending, state.hourly_capacity)
    next_state = replace(state, creators=_forecast(tuple(creators), hour, predict),
                         dispatched=state.dispatched + dispatched)
    return _record(next_state, hour, pending - dispatched, "Avanço de 1 hora",
                   f"{new_clicks} cliques · {new_sales} vendas · {dispatched} despachos.")


def increase_capacity(state: Simulation, extra_per_hour: int) -> Simulation:
    if state.current.hour == HORIZON:
        return state
    if extra_per_hour <= 0:
        raise ValueError("O aumento deve ser positivo.")
    updated = replace(state, hourly_capacity=state.hourly_capacity + extra_per_hour)
    return _record(updated, state.current.hour, state.current.backlog, "Intervenção",
                   f"+{extra_per_hour} despachos por hora até o encerramento.")
