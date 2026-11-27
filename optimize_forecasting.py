"""executa a busca, avaliação final e gravação dos modelos operacionais."""

import json
import pickle
import threading
import time
from importlib.metadata import version

import joblib
import numpy as np
import pandas as pd
import psutil
from catboost import CatBoostRegressor
from lightgbm import LGBMRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import GroupKFold, RandomizedSearchCV
from xgboost import XGBRegressor

from forecasting import MODEL_DIR, estimate, horizon_bin, prediction_bands
from forecasting_features import HORIZON, columns, experiment_data

SEED = 42
SAMPLE_HOURS = (0, 1, 3, 6, 9, 12, 15, 18, 21, 23)


def split_campaigns(rows):
    return (
        rows[rows.campaign < 1080],
        rows[(rows.campaign >= 1080) & (rows.campaign < 1320)],
        rows[(rows.campaign >= 1320) & (rows.campaign < 1440)],
        rows[rows.campaign >= 1440],
    )


def families(poisson):
    yield "Random Forest", RandomForestRegressor(
        criterion="poisson" if poisson else "squared_error", n_jobs=1, random_state=SEED,
    ), {"n_estimators": [40, 70, 100], "max_depth": [6, 10, None], "min_samples_leaf": [3, 8, 14]}
    yield "XGBoost", XGBRegressor(
        objective="count:poisson" if poisson else "reg:squarederror", n_jobs=1, random_state=SEED,
        tree_method="hist",
    ), {"n_estimators": [60, 100, 160], "max_depth": [3, 5, 7], "learning_rate": [.05, .10, .18]}
    yield "LightGBM", LGBMRegressor(
        objective="poisson" if poisson else "regression", n_jobs=1, verbosity=-1, random_state=SEED,
    ), {"n_estimators": [60, 100, 160], "num_leaves": [12, 24, 40], "learning_rate": [.05, .10, .18]}
    yield "CatBoost", CatBoostRegressor(
        loss_function="Poisson" if poisson else "RMSE", thread_count=1, verbose=False,
        random_seed=SEED, allow_writing_files=False,
        **({"l2_leaf_reg": 30, "leaf_estimation_iterations": 1} if poisson else {}),
    ), {"iterations": [50, 75, 100] if poisson else [60, 100, 160], "depth": [4, 6, 8],
        "learning_rate": [.025, .04, .06] if poisson else [.05, .10, .18]}


def measure_fit(model, inputs, target, **kwargs):
    proc = psutil.Process()
    start_rss = proc.memory_info().rss
    peak = [start_rss]
    completed = threading.Event()

    def sample():
        while not completed.wait(.02):
            peak[0] = max(peak[0], proc.memory_info().rss)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    started = time.perf_counter()
    try:
        model.fit(inputs, target, **kwargs)
    finally:
        elapsed = time.perf_counter() - started
        peak[0] = max(peak[0], proc.memory_info().rss)
        completed.set()
        sampler.join()
    return elapsed, (peak[0] - start_rss) / 2**20


def point_metrics(y, prediction):
    error = np.asarray(y) - prediction
    total = np.asarray(y).sum()
    return {"mae": float(np.abs(error).mean()), "rmse": float(np.sqrt(np.square(error).mean())),
            "wape": float(np.abs(error).sum() / total) if total else None}


def rank(row):
    return row["validation"]["mae"], row["family"] != "Random Forest", row["name"]


def candidate(stage, family, loss, extended, estimator, seconds=0., memory=0., params=None):
    return {
        "stage": stage, "family": family, "loss": loss, "extended": extended, "estimator": estimator,
        "columns": columns(stage, extended), "name": f"{family} · {loss} · {'com novos' if extended else 'base'}",
        "train_seconds": seconds, "peak_rss_delta_mib": memory, "params": params or {},
    }


def fit_candidates(stage, training, validation):
    contenders = [candidate(stage, "Baseline", "Estatístico", False, None)]
    forest = RandomForestRegressor(n_estimators=80, min_samples_leaf=5, n_jobs=1, random_state=SEED)
    seconds, memory = measure_fit(forest, training[columns(stage, False)], training.remaining)
    contenders.append(candidate(stage, "Random Forest", "Original", False, forest, seconds, memory))
    for extended in ((False, True) if stage == "during" else (False,)):
        inputs = training[columns(stage, extended)]
        for poisson in (False, True):
            loss = "Poisson" if poisson else "Convencional"
            for family, estimator, space in families(poisson):
                search = RandomizedSearchCV(
                    estimator, space, n_iter=3, cv=GroupKFold(3), scoring="neg_mean_absolute_error",
                    n_jobs=1, random_state=SEED, error_score="raise",
                )
                seconds, memory = measure_fit(search, inputs, training.remaining, groups=training.campaign)
                model = candidate(stage, family, loss, extended, search.best_estimator_, seconds, memory,
                                  search.best_params_)
                contenders.append(model)
                print(f"{stage}: {model['name']} ({seconds:.2f} s)", flush=True)
    for model in contenders:
        model["validation"] = point_metrics(validation.remaining, estimate(model, validation))
    return contenders


def calibrate(model, calibration):
    errors = calibration.remaining.to_numpy() - estimate(model, calibration)
    bins = horizon_bin(calibration.hours)
    offsets = [np.quantile(errors[bins == index] if np.any(bins == index) else errors, [.1, .5, .9]).tolist()
               for index in range(5)]
    return {**model, "offsets": offsets}


def benchmark(model, test):
    started = time.perf_counter()
    for _ in range(3):
        prediction = estimate(model, test)
    elapsed = (time.perf_counter() - started) / 3
    report = {key: value for key, value in model.items() if key != "estimator"}
    report.update(test=point_metrics(test.remaining, prediction),
                  batch_ms_per_record=1000 * elapsed / len(test),
                  model_kib=len(pickle.dumps(model["estimator"])) / 1024 if model["estimator"] is not None else 0.,
                  scenarios={label: point_metrics(test.remaining.iloc[positions], prediction[positions])
                             for label, positions in test.groupby("scenario").indices.items()})
    return report


def coverage(model, test):
    truth = test.remaining.to_numpy()
    low, median, high = prediction_bands(model, test).T
    return {"coverage_80": float(np.mean((truth >= low) & (truth <= high))),
            "at_or_below_p10": float(np.mean(truth <= low)),
            "at_or_below_p50": float(np.mean(truth <= median)),
            "at_or_below_p90": float(np.mean(truth <= high)),
            "width": float(np.mean(high - low)), "p50_mae": point_metrics(truth, median)["mae"]}


def alert_evaluation(test, selected):
    rows = test.copy()
    rows["producer"] = (rows.campaign - rows.campaign.min()) // 4
    rows["prediction"] = 0
    for stage, mask in (("before", rows.hours == 0), ("during", rows.hours > 0)):
        rows.loc[mask, "prediction"] = prediction_bands(selected[stage], rows[mask])[:, 1]
    rows["historical"] = rows.reach * rows.historical_ctr * rows.historical_conversion
    totals = rows.groupby(["producer", "hours"])[["sales", "remaining", "prediction", "historical"]].sum()
    rng = np.random.default_rng(901)
    predicted, actual, leads = 0, 0, []
    correct = 0
    for _, segment in totals.groupby(level=0):
        slots = max(1, round(segment.historical.iloc[0] * rng.uniform(.7, 1.6) / HORIZON))
        pending = observed = 0
        alert_hour = overload_hour = None
        for (_, hour), values in segment.iterrows():
            if hour:
                pending = max(0, pending + values.sales - observed - slots)
                observed = values.sales
            capacity = slots * (HORIZON - hour)
            if alert_hour is None and pending + values.prediction > capacity:
                alert_hour = hour
            if overload_hour is None and pending > capacity:
                overload_hour = hour
        final_sales = segment.sales.iloc[-1] + segment.remaining.iloc[-1]
        if overload_hour is None and pending + final_sales - observed > slots:
            overload_hour = HORIZON
        predicted += alert_hour is not None
        actual += overload_hour is not None
        if alert_hour is not None and overload_hour is not None:
            correct += 1
            leads.append(overload_hour - alert_hour)
    return {"producers": int(rows.producer.nunique()), "alerts": predicted, "overloads": actual,
            "true_positives": correct, "precision": correct / predicted if predicted else None,
            "recall": correct / actual if actual else None,
            "median_lead_hours": float(np.median(leads)) if leads else None,
            "in_advance": int(sum(lead > 0 for lead in leads))}


def main():
    data = experiment_data()
    partitions = split_campaigns(data)
    selected, finalists, reports = {}, {}, {}
    for stage in ("before", "during"):
        training, validation, calibration = (
            part[part.hours.eq(0) if stage == "before" else part.hours.gt(0)] for part in partitions[:3]
        )
        contenders = fit_candidates(stage, training[training.hours.isin(SAMPLE_HOURS)], validation)
        winner = min(contenders, key=rank)
        selected[stage] = calibrate(winner, calibration)
        if stage == "during":
            fallback = min((row for row in contenders if not row["extended"]), key=rank)
            selected["fallback"] = calibrate(fallback, calibration)
        finalists[stage] = contenders
    for stage, contenders in finalists.items():
        final_split = partitions[-1]
        test = final_split[final_split.hours.eq(0) if stage == "before" else final_split.hours.gt(0)]
        reports[stage] = {"winner": selected[stage]["name"], "coverage": coverage(selected[stage], test),
                          "candidates": [benchmark(row, test) for row in contenders]}
    report = {
        "stages": reports, "alerts": alert_evaluation(partitions[-1], selected),
        "fallback": selected["fallback"]["name"],
        "campaigns": [len(part.campaign.unique()) for part in partitions],
        "versions": {name: version(name) for name in ("scikit-learn", "xgboost", "lightgbm", "catboost", "numpy", "pandas")},
    }
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(selected, MODEL_DIR / "selected.joblib", compress=3)
    (MODEL_DIR / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print({stage: entry["winner"] for stage, entry in reports.items()}, flush=True)


if __name__ == "__main__":
    main()
