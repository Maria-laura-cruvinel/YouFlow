"""leitura da base sintética de reprodução de eventos, usada separadamente do treinamento."""

from collections import defaultdict
from csv import DictReader
from dataclasses import dataclass
from pathlib import Path

from simulation import HORIZON, Creator

DEMO = Path(__file__).resolve().parents[2] / "data" / "demo"


@dataclass(frozen=True)
class Campaign:
    id: str
    creator: Creator
    producer: str
    product: str
    scenario: str
    creator_id: str
    product_name: str


@dataclass(frozen=True)
class CampaignEvent:
    id: str
    campaign: str
    views: int
    clicks: int
    sales: int


@dataclass(frozen=True)
class ProducerEvent:
    producer: str
    slots: int
    external: int


@dataclass(frozen=True)
class Dataset:
    campaigns: dict[str, Campaign]
    backlogs: dict[str, int]
    campaign_events: dict[int, tuple[CampaignEvent, ...]]
    producer_events: dict[int, tuple[ProducerEvent, ...]]
    capacity_plan: dict[str, tuple[int, ...]]


def _rows(directory: Path, table: str) -> list[dict[str, str]]:
    with (directory / f"{table}.csv").open(encoding="utf-8-sig", newline="") as source:
        return list(DictReader(source))


def load_dataset(directory: Path = DEMO) -> Dataset:
    creators = {
        row["creator_id"]: Creator(row.get("creator_name") or row["creator_id"], int(row["historical_reach"]),
                                   float(row["engagement_rate"]), float(row["historical_ctr"]),
                                   float(row["historical_cvr"]))
        for row in _rows(directory, "creators")
    }
    producers = _rows(directory, "producers")
    backlogs = {row["producer_id"]: int(row["initial_backlog"]) for row in producers}
    capacities = {row["producer_id"]: int(row["daily_capacity"]) for row in producers}
    products = {row["product_id"]: row for row in _rows(directory, "products")}
    campaigns = {}
    for row in _rows(directory, "campaigns"):
        if int(row["start_hour"]) != 0:
            raise ValueError("O replay exige campanhas sincronizadas na hora zero.")
        product = products[row["product_id"]]
        campaign = Campaign(row["campaign_id"], creators[row["creator_id"]],
                            product["producer_id"], row["product_id"], row["scenario"],
                            row["creator_id"], product.get("product_name") or row["product_id"])
        campaigns[campaign.id] = campaign

    campaign_events = defaultdict(list)
    seen = set()
    for row in _rows(directory, "campaign_events"):
        hour = int(row["hour"])
        event = CampaignEvent(row["event_id"], row["campaign_id"], int(row["views"]),
                              int(row["clicks"]), int(row["sales"]))
        if event.id in seen or event.campaign not in campaigns or not 1 <= hour <= HORIZON:
            raise ValueError(f"Evento de campanha inválido: {event.id}")
        if not 0 <= event.sales <= event.clicks <= event.views:
            raise ValueError(f"Contagens inválidas: {event.id}")
        seen.add(event.id)
        campaign_events[hour].append(event)

    producer_events = defaultdict(list)
    plans: dict[str, dict[int, int]] = {producer: {} for producer in backlogs}
    for row in _rows(directory, "producer_events"):
        hour = int(row["hour"])
        event = ProducerEvent(row["producer_id"], int(row["dispatch_slots"]), int(row["external_orders"]))
        plan = plans[event.producer]
        if hour in plan or not 1 <= hour <= HORIZON or min(event.slots, event.external) < 0:
            raise ValueError(f"Evento operacional inválido: {event.producer}/{hour}")
        producer_events[hour].append(event)
        plan[hour] = event.slots

    capacity_plan = {}
    for producer, plan in plans.items():
        if len(plan) != HORIZON or sum(plan.values()) != capacities[producer]:
            raise ValueError(f"Plano de expedição incompatível com a capacidade diária: {producer}")
        capacity_plan[producer] = tuple(plan[h] for h in range(1, HORIZON + 1))
    return Dataset(campaigns, backlogs, {h: tuple(events) for h, events in campaign_events.items()},
                   {h: tuple(events) for h, events in producer_events.items()}, capacity_plan)
