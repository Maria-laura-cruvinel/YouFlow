"""seleciona perfis de campanhas registradas e ajusta o plano de capacidade conhecido."""

from .events import Campaign

SCENARIOS = (
    "Operação normal", "Viralização", "Baixa conversão", "Campanhas simultâneas",
    "Redução de capacidade", "Intervenção preventiva",
    "Demonstração YouFlow",
)
PROFILE = {
    "Operação normal": "normal",
    "Viralização": "viral",
    "Baixa conversão": "low_conversion",
}


def matches(campaign: Campaign, scenario: str) -> bool:
    if scenario == "Demonstração YouFlow":
        return campaign.id == "CA01"
    return scenario not in PROFILE or campaign.scenario == PROFILE[scenario]


def planned_slots(base: tuple[int, ...], scenario: str) -> tuple[int, ...]:
    if scenario == "Redução de capacidade":
        return tuple(slots // 2 if 6 <= hour <= 15 else slots for hour, slots in enumerate(base, 1))
    return base
