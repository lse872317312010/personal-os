"""Cross-check the periodic limit using time integrals of both smooth segments."""
import math
import unittest

from ecosystem.core import Error
from integrations.oeal_periodic import periodic


class PeriodicLimit(unittest.TestCase):
    @staticmethod
    def integrals(initial, equilibrium, duration):
        # Integral of (a + b exp(-k t)) and of its square. No energy balance here.
        k = 375.0
        a, b = equilibrium, initial - equilibrium
        area = -math.expm1(-k * duration) / k
        square = -math.expm1(-2 * k * duration) / (2 * k)
        return (a * duration + b * area,
                a**2 * duration + 2 * a * b * area + b**2 * square)

    def test_all_integer_millisecond_and_percent_pairs(self):
        count = 0
        for period in range(2, 101):
            for high in range(1, period):
                if high * 100 % period:
                    continue
                count += 1
                on, off = high / 1000, (period - high) / 1000
                # Obtain the steady state via the HIGH end, independent of
                # extrapolating the saved first LOW end.
                peak_once = (1.0 - math.exp(-375 * on)) / 0.3
                peak = peak_once / (1.0 - math.exp(-375 * (on + off)))
                valley = peak * math.exp(-375 * off)
                result = periodic(dict(frame_s=1, period_ms=period, high_ms=high,
                                       duty_pct=100 * high // period,
                                       final_id_a=peak_once * math.exp(-375 * off)))
                up = self.integrals(valley, 1 / 0.3, on)
                down = self.integrals(peak, 0.0, off)
                mean = (up[0] + down[0]) / (on + off)
                rms = math.sqrt((up[1] + down[1]) / (on + off))
                with self.subTest(period=period, high=high):
                    for field, value in (("front_end_a", valley), ("back_end_a", peak),
                                         ("common_mean_a", mean), ("constant_rms_a", mean),
                                         ("pulse_rms_a", rms), ("pulse_peak_to_peak_a", peak - valley),
                                         ("constant_peak_to_peak_a", 0.0)):
                        self.assertAlmostEqual(result[field], value, delta=1e-11)
                    self.assertGreater(result["rms_above_constant_pct"], 0.0)
        self.assertEqual(count, 420)

    def test_reject_invalid_cycle_and_wrong_endpoint(self):
        case = dict(frame_s=5, period_ms=10, high_ms=3, duty_pct=30,
                    final_id_a=-math.expm1(-.375 * 3) * math.exp(-.375 * 7) / .3)
        for invalid in (dict(high_ms=0), dict(period_ms=200), dict(duty_pct=31),
                        dict(period_ms=True), dict(final_id_a=True), dict(final_id_a=float("nan")),
                        dict(final_id_a=float("inf")), dict(final_id_a=case["final_id_a"] + 1e-4)):
            with self.subTest(invalid=invalid), self.assertRaises(Error):
                periodic({**case, **invalid})
