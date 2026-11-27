import unittest
from unittest.mock import Mock

from simulation import (
    HORIZON,
    PRODUCERS,
    advance,
    increase_capacity,
    risk_status,
    start,
)


class SimulationTests(unittest.TestCase):
    def setUp(self):
        self.producer = PRODUCERS[0]
        self.predict = Mock(side_effect=lambda reach, eng, ctr, conv, hour, clicks, sales: 120 - hour)

    def begin(self, scenario="Normal"):
        return start(self.producer, self.producer.creators[:2], scenario, 42, self.predict)

    def test_model_inputs_and_order_conservation_through_closing(self):
        state = self.begin()
        self.assertEqual(state.current.future, 240)
        for hour in range(HORIZON):
            state = advance(state, hour, self.predict)
            observed_sales = sum(creator.sales for creator in state.creators)
            self.assertEqual(state.current.backlog + state.dispatched,
                             self.producer.initial_backlog + observed_sales)
            self.assertEqual(state.current.demand, state.current.backlog + state.current.future)
            self.assertEqual(state.current.capacity, self.producer.hourly_capacity * (23 - hour))
            self.assertTrue(all(creator.sales <= creator.clicks for creator in state.creators))
        self.assertEqual(state.current.future, 0)
        self.assertEqual(state.current.hour, 24)
        self.assertIs(advance(state, 24, self.predict), state)
        self.assertIs(increase_capacity(state, 3), state)
        calls = [call.args for call in self.predict.call_args_list]
        self.assertEqual([args[4] for args in calls], [hour for hour in range(24) for _ in range(2)])
        self.assertEqual(calls[0], (56000, .065, .023, .046, 0, 0, 0))
        self.assertTrue(any(args[5] > 0 and args[6] > 0 for args in calls))

    def test_intervention_records_risk_change_without_creating_orders(self):
        initial = self.begin()
        self.assertEqual(initial.current.status, "Crítico")
        self.assertEqual(initial.events[-1].kind, "Alerta")
        state = advance(initial, 0, self.predict)
        updated = increase_capacity(state, 15)
        self.assertEqual(updated.current.status, "Normal")
        self.assertEqual(updated.current.capacity - state.current.capacity, 15 * 23)
        self.assertEqual(updated.current.demand, state.current.demand)
        self.assertEqual(updated.dispatched, state.dispatched)
        self.assertEqual([event.kind for event in updated.events[-2:]], ["Intervenção", "Alerta normalizado"])
        self.assertEqual([event.id for event in updated.events], list(range(1, len(updated.events) + 1)))

    def test_scenarios_are_reproducible_and_change_observations(self):
        def finish(scenario):
            state = self.begin(scenario)
            for hour in range(24):
                state = advance(state, hour, self.predict)
            return state

        normal = finish("Normal")
        self.assertEqual(normal, finish("Normal"))
        viral = finish("Viral")
        low = finish("Baixa conversão")
        self.assertGreater(sum(c.clicks for c in viral.creators), sum(c.clicks for c in normal.creators))
        self.assertLess(sum(c.sales for c in low.creators), sum(c.sales for c in normal.creators))

    def test_repeated_tick_and_unassociated_creator(self):
        state = advance(self.begin(), 0, self.predict)
        self.predict.reset_mock()
        self.assertIs(advance(state, 0, self.predict), state)
        self.predict.assert_not_called()
        with self.assertRaises(ValueError):
            start(self.producer, PRODUCERS[1].creators, "Normal", 42, self.predict)

    def test_risk_thresholds(self):
        self.assertEqual([risk_status(demand, 100) for demand in (79, 80, 100, 101, 130, 131)],
                         ["Normal", "Atenção", "Atenção", "Alto", "Alto", "Crítico"])
        self.assertEqual(risk_status(1, 0), "Crítico")
        self.assertEqual(risk_status(0, 0), "Normal")
