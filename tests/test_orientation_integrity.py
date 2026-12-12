"""Load scale, per-orientation geometry and input file protection."""

from dataclasses import replace
import json
import math
import os
from pathlib import Path
import tempfile
import unittest

from sliprank.cli import run_case
from sliprank.schmid import SlipRankError, evaluate, requests_from_mapping


def request(xyz, **extra):
    return requests_from_mapping({
        "label": "synthetic", "structure": "bcc", "loading": "tension",
        "load": {"frame": "cartesian", "xyz": xyz}, **extra,
    })[0]


class DirectionTests(unittest.TestCase):
    def test_cartesian_scale_does_not_change_schmid_factors(self):
        for scale in (1.0, 1e-200, 1e200, 1e-160, 1.7e308, 5e-324):
            with self.subTest(scale=scale):
                got = evaluate(request([scale, 0.0, scale]))
                ref = evaluate(request([1.0, 0.0, 1.0]))
                self.assertEqual(len(got.systems), len(ref.systems))
                by_id = {(s.family, s.plane, s.direction): s for s in ref.systems}
                for s in got.systems:
                    expected = by_id[s.family, s.plane, s.direction]
                    self.assertAlmostEqual(s.schmid_tension, expected.schmid_tension, places=14)
                    self.assertTrue(math.isfinite(s.active_schmid))
                    self.assertLessEqual(s.active_schmid, 0.5 + 1e-14)

    def test_unrepresentable_input_or_stress_has_a_domain_error(self):
        with self.assertRaisesRegex(SlipRankError, "load.xyz"):
            request([10**500, 0, 1])
        with self.assertRaisesRegex(SlipRankError, "CRSS"):
            evaluate(request([0, 0, 1], applied_stress_MPa=400, crss_MPa={"slip_110": 1e308}))

    def test_mixed_axis_ratios_and_loads_do_not_share_scores(self):
        for ratio in (1.587, 1.61, 1.587):
            for loading in ("tension", "compression"):
                case = request([0, 0, 1], structure="hcp", loading=loading, c_over_a=ratio)
                twin = max(s.active_schmid for s in evaluate(case).systems if s.family == "twin_10_12")
                expected = 1 / math.sqrt(2 + ratio**2 / 3 + 3 / ratio**2) if loading == "tension" else 0
                self.assertAlmostEqual(twin, expected, places=14)

    def test_per_orientation_names_override_the_example_template(self):
        data = json.loads((Path(__file__).parents[1] / "examples/c_axis_tension.json").read_text("utf-8"))
        data["orientations"] = [
            {"name": "alpha", "load": {"frame": "cartesian", "xyz": [1, 0, 0]}},
            {"name": "fallback", "orientation_name": "beta"},
            {},
        ]
        self.assertEqual([r.orientation_name for r in requests_from_mapping(data)], ["alpha", "beta", "c-axis"])

    def test_direct_evaluation_rejects_nonfinite_physical_parameters(self):
        ref = request([0, 0, 1], structure="hcp")
        for field, value in [("c_over_a", math.nan), ("applied_stress_MPa", math.inf),
                             ("crss_MPa", (("basal_a", math.nan),))]:
            with self.subTest(field=field), self.assertRaises(SlipRankError):
                evaluate(replace(ref, **{field: value}))

    def test_output_links_and_non_file_targets(self):
        path = Path(__file__).parents[1] / "examples/c_axis_tension.json"
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            source = dest / "retained.svg"
            source.write_bytes(b"preserve")
            os.link(source, dest / "ranking.svg")
            (dest / "summary.json").mkdir()
            with self.assertRaises(SlipRankError):
                run_case(path, dest)
            self.assertFalse((dest / "systems.csv").exists())
            (dest / "summary.json").rmdir()
            message = run_case(path, dest)
            self.assertEqual(source.read_bytes(), b"preserve")
            self.assertFalse((dest / "ranking.svg").samefile(source))
            self.assertEqual(message.splitlines()[-4:], [
                "已写 report.md", "已写 systems.csv", "已写 summary.json", "已写 ranking.svg",
            ])

    def test_cli_never_overwrites_an_input_or_a_link_to_it(self):
        for hardlink in (False, True):
            with self.subTest(hardlink=hardlink), tempfile.TemporaryDirectory() as folder:
                dest = Path(folder)
                path = dest / ("case.json" if hardlink else "summary.json")
                raw = json.dumps({"label": "user", "structure": "bcc", "loading": "tension",
                                  "load": {"frame": "miller", "indices": [0, 0, 1]}}).encode()
                path.write_bytes(raw)
                if hardlink:
                    os.link(path, dest / "ranking.svg")
                with self.assertRaises(SlipRankError):
                    run_case(path, dest)
                self.assertEqual(path.read_bytes(), raw)
                self.assertFalse((dest / "report.md").exists())
