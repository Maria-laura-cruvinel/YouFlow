import unittest

import numpy as np

from forecasting import MODEL_DIR, OperationalForecast, load_optimized, prediction_bands
from forecasting_features import EXTRA, experiment_data, online_features
from optimize_forecasting import candidate, point_metrics, rank, split_campaigns
from src.simulation.engine import advance_replay, start_replay
from src.simulation.events import load_dataset


class ForecastingTests(unittest.TestCase):
    def test_disjoint_campaigns_and_no_future_observations(self):
        rows = experiment_data(n=1442)
        partitions = [set(part.campaign) for part in split_campaigns(rows)]
        self.assertEqual([len(part) for part in partitions], [1080, 240, 120, 2])
        self.assertEqual(len(set.union(*partitions)), sum(map(len, partitions)))
        campaign = rows[rows.campaign == 0]
        current = campaign.iloc[8]
        history = list(campaign.iloc[:8][["clicks", "sales"]].itertuples(index=False, name=None))
        result = online_features(current.reach, current.engagement, current.historical_ctr,
                                 current.historical_conversion, 8, current.clicks, current.sales, history)
        self.assertEqual([result[key] for key in EXTRA], [current[key] for key in EXTRA])
        self.assertNotIn("remaining", result)
        self.assertNotIn("scenario", result)

    def test_selection_ignores_test_and_preserves_forest_on_tie(self):
        rows = [
            {"name": "LightGBM", "family": "LightGBM", "validation": {"mae": 10}, "test": {"mae": 1}},
            {"name": "Random Forest", "family": "Random Forest", "validation": {"mae": 10}, "test": {"mae": 99}},
        ]
        self.assertEqual(min(rows, key=rank)["name"], "Random Forest")
        self.assertIsNone(point_metrics(np.array([0, 0]), np.array([1, 2]))["wape"])

    def test_bands_and_replay_aggregation(self):
        models = {
            key: {**candidate("before" if key == "before" else "during", "Baseline", "Estatístico", False, None),
                  "offsets": [[-8, 0, 8]] * 5}
            for key in ("before", "during", "fallback")
        }
        forecast = OperationalForecast(models)
        rows = experiment_data(n=2)
        bounds = prediction_bands(models["before"], rows[rows.hours == 0])
        self.assertTrue(np.all(bounds >= 0))
        self.assertTrue(np.all(np.diff(bounds, axis=1) >= 0))
        data = load_dataset()
        state = start_replay(data, ("P01",), ("CA01", "CA02"), "Campanhas simultâneas", forecast)
        state = advance_replay(state, 0, data, forecast)
        predictions = [entry for entry in state.inferences if entry.hour == 1]
        snapshot = state.snapshots[-1]
        self.assertEqual(snapshot.p10, sum(entry.p10 for entry in predictions))
        self.assertEqual(snapshot.future, sum(entry.future for entry in predictions))
        self.assertEqual(snapshot.p90, sum(entry.p90 for entry in predictions))
        self.assertEqual(forecast.interval(50000, .05, .02, .05, 24, 400, 20)[:3], (0, 0, 0))

    @unittest.skipUnless((MODEL_DIR / "selected.joblib").exists(), "artefatos ainda não gerados")
    def test_saved_models_and_report(self):
        forecast, report = load_optimized()
        for stage, hour in (("before", 0), ("during", 8)):
            result = report["stages"][stage]
            self.assertEqual(result["winner"], min(result["candidates"], key=rank)["name"])
            self.assertEqual({row["family"] for row in result["candidates"]},
                             {"Baseline", "Random Forest", "XGBoost", "LightGBM", "CatBoost"})
            p10, p50, p90, name = forecast.interval(50000, .05, .02, .05, hour, 0, 0, history=())
            self.assertLessEqual(0, p10)
            self.assertLessEqual(p10, p50)
            self.assertLessEqual(p50, p90)
            self.assertEqual(name, result["winner"])
