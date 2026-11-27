"""carrega os artefatos selecionados e aplica previsões pontuais e probabilísticas."""

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from forecasting_features import HORIZON, online_features

MODEL_DIR = Path(__file__).resolve().parent / "data" / "models"


def estimate(candidate, rows):
    estimator = candidate["estimator"]
    if estimator is None:
        if candidate["stage"] == "before":
            return (rows.reach * rows.historical_ctr * rows.historical_conversion).to_numpy()
        return (rows.sales / rows.hours * (HORIZON - rows.hours)).to_numpy()
    frame = rows[candidate["columns"]]
    if candidate["family"] == "CatBoost":
        result = estimator.predict(frame, thread_count=1)
    else:
        result = estimator.predict(frame)
    return np.maximum(result, 0)


def horizon_bin(hours):
    return np.digitize(hours, [1, 5, 12, 19])


def prediction_bands(candidate, rows):
    point = estimate(candidate, rows)
    offsets = np.asarray([candidate["offsets"][int(index)] for index in horizon_bin(rows.hours)])
    raw = np.maximum(point[:, None] + offsets, 0)
    return np.column_stack((np.floor(raw[:, 0]), np.rint(raw[:, 1]), np.ceil(raw[:, 2]))).astype(int)


class OperationalForecast:
    def __init__(self, candidates):
        self.candidates = candidates

    def interval(self, *features, history=None):
        hour = features[4]
        if hour >= HORIZON:
            return 0, 0, 0, "Horizonte encerrado"
        stage = "before" if hour == 0 else "during"
        candidate = self.candidates["fallback" if stage == "during" and history is None else stage]
        row = pd.DataFrame([online_features(*features, history=history or ())])
        low, median, high = prediction_bands(candidate, row)[0]
        return int(low), int(median), int(high), candidate["name"]

    def __call__(self, *features):
        return self.interval(*features)[1]


def load_optimized(directory=MODEL_DIR):
    report = json.loads((directory / "metrics.json").read_text(encoding="utf-8"))
    candidates = joblib.load(directory / "selected.joblib")
    return OperationalForecast(candidates), report
