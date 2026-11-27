import unittest
from dataclasses import replace
from unittest.mock import Mock

from src.simulation.clock import SPEEDS, Clock
from src.simulation.engine import advance_replay, intervene, start_replay
from src.simulation.events import load_dataset
from src.simulation.scenarios import matches


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_dataset()

    def setUp(self):
        self.predict = Mock(return_value=60)

    def start(self, data=None, scenario="Campanhas simultâneas"):
        return start_replay(data or self.data, ("P01", "P02"), ("CA01", "CA07"), scenario, self.predict)

    def test_clock_speeds_pause_and_resume(self):
        for seconds in SPEEDS.values():
            running = Clock().resume(10, seconds)
            self.assertFalse(running.due(10 + seconds - .1))
            self.assertTrue(running.due(10 + seconds))
            paused = running.pause()
            self.assertFalse(paused.due(100))
            self.assertTrue(paused.resume(100, seconds).due(100 + seconds))

    def test_no_future_input_and_no_duplicate_events(self):
        initial = self.start()
        first = advance_replay(initial, 0, self.data, self.predict)
        altered = replace(self.data, campaign_events={1: self.data.campaign_events[1]},
                          producer_events={1: self.data.producer_events[1]})
        self.assertEqual(first, advance_replay(initial, 0, altered, self.predict))
        self.assertIs(first, advance_replay(first, 0, self.data, self.predict))
        ca01 = next(event for event in self.data.campaign_events[1] if event.campaign == "CA01")
        self.assertEqual(self.predict.call_args_list[-2].args[-3:], (1, ca01.clicks, ca01.sales))
        self.assertEqual(initial.traffic["CA01"].sales, 0)

    def test_producer_accounting_and_reproducible_closing(self):
        def run():
            state = self.start()
            for hour in range(24):
                state = advance_replay(state, hour, self.data, self.predict)
                for producer, key in (("P01", "CA01"), ("P02", "CA07")):
                    operation = state.operations[producer]
                    self.assertEqual(operation.pending + operation.dispatched,
                                     self.data.backlogs[producer] + operation.external + state.traffic[key].sales)
                    point = next(p for p in reversed(state.snapshots) if p.producer == producer)
                    self.assertEqual(point.traffic, state.traffic[key])
                    self.assertEqual(point.capacity, sum(state.plans[producer][hour + 1:]))
            return state

        closed = run()
        self.assertEqual(closed, run())
        self.assertEqual(closed.hour, 24)
        self.assertIs(closed, advance_replay(closed, 24, self.data, self.predict))
        self.assertTrue(all(item.future == 0 for item in closed.inferences if item.hour == 24))
        self.assertEqual(len(closed.inferences), 50)

    def test_zero_capacity_alert_intervention_and_nonnegative_prediction(self):
        self.predict.return_value = -3
        data = replace(self.data, capacity_plan={**self.data.capacity_plan, "P01": (0,) * 24})
        initial = self.start(data)
        self.assertTrue(all(item.future == 0 for item in initial.inferences))
        self.assertTrue(any(event.priority == "Crítico" and event.entity == "P01" for event in initial.feed))
        state = advance_replay(initial, 0, data, self.predict)
        changed = intervene(state, "P01", 12, data)
        self.assertEqual(changed.operations, state.operations)
        self.assertEqual(changed.inferences, state.inferences)
        self.assertEqual(changed.plans["P01"][:1], (0,))
        self.assertEqual(changed.plans["P01"][1:], (12,) * 23)
        self.assertEqual(changed.plans["P02"], state.plans["P02"])
        after = advance_replay(changed, 1, data, self.predict)
        self.assertGreater(after.operations["P01"].dispatched, state.operations["P01"].dispatched)

    def test_recorded_profiles_and_capacity_scenarios(self):
        self.assertTrue(matches(self.data.campaigns["CA01"], "Viralização"))
        self.assertTrue(matches(self.data.campaigns["CA07"], "Baixa conversão"))
        self.assertFalse(matches(self.data.campaigns["CA01"], "Operação normal"))
        reduced = self.start(scenario="Redução de capacidade")
        self.assertEqual(reduced.plans["P01"][5], self.data.capacity_plan["P01"][5] // 2)
        preventive = self.start(scenario="Intervenção preventiva")
        self.assertEqual(preventive.plans["P01"][0], self.data.capacity_plan["P01"][0] + 3)
