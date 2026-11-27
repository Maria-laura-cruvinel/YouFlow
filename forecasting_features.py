"""atributos de previsão calculados com observações disponíveis no instante da inferência."""

import numpy as np
import pandas as pd

from model import BASE, FEATURES
from simulation import HORIZON

EXTRA = ["click_growth", "click_acceleration", "recent_conversion", "historical_deviation", "remaining_hours"]
SCENARIOS = ("Normal", "Viral", "Baixa conversão")


def online_features(reach, engagement, ctr, conversion, hour, clicks, sales, history=()):
    row = dict(zip(FEATURES, (reach, engagement, ctr, conversion, hour, clicks, sales)))
    points = [*history[-8:], (clicks, sales)]
    rates = []
    for end in (len(points) - 1, len(points) - 4, len(points) - 7):
        start = max(0, end - 3)
        rates.append((points[end][0] - points[start][0]) / (end - start) if end > start else 0)
    previous = points[max(0, len(points) - 4)]
    recent_clicks = clicks - previous[0]
    recent_conversion = (sales - previous[1]) / recent_clicks if recent_clicks else conversion
    row.update(zip(EXTRA, (
        rates[0] - rates[1], rates[0] - 2 * rates[1] + rates[2], recent_conversion,
        sales / clicks - conversion if clicks else 0., HORIZON - hour,
    )))
    return row


def experiment_data(n=1800, seed=42):
    rng = np.random.default_rng(seed)
    rows = []
    for campaign in range(n):
        reach = int(rng.integers(5000, 180001))
        engagement, ctr, conversion = rng.uniform([.015, .005, .015], [.12, .045, .09])
        scenario = SCENARIOS[int(rng.integers(0, 3))]
        expected = reach * ctr * (.65 + 5 * engagement) * rng.lognormal(0, .35)
        rates = expected * np.linspace(2, 1, HORIZON) / 36
        realized_conversion = conversion * rng.lognormal(0, .25)
        if scenario == "Viral":
            rates[int(rng.integers(3, 10)):] *= rng.uniform(2.4, 4.8)
        elif scenario == "Baixa conversão":
            realized_conversion *= rng.uniform(.12, .42)
        clicks = rng.poisson(rates)
        sales = rng.binomial(clicks, min(.95, realized_conversion))
        totals = list(zip(np.r_[0, clicks.cumsum()], np.r_[0, sales.cumsum()]))
        total_sales = int(totals[-1][1])
        for hour, (click_count, sale_count) in enumerate(totals[:-1]):
            row = online_features(reach, engagement, ctr, conversion, hour, click_count, sale_count, totals[:hour])
            row.update(campaign=campaign, scenario=scenario, remaining=total_sales - int(sale_count))
            rows.append(row)
    return pd.DataFrame(rows)


def columns(stage, extended):
    if stage == "before":
        return BASE
    return FEATURES + EXTRA if extended else FEATURES
