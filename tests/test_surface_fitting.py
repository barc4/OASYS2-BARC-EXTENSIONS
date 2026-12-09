from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np

from dabam2d import io
from orangecontrib.barc.dabam2d.utils.surface_fitting import (
    fit_statistics, fit_surfaces, fitting_script, parse_modes, read_saved_surface,
)
from orangecontrib.barc.dabam2d.utils.surface_statistics import format_height_statistics


class SurfaceFittingTests(unittest.TestCase):
    def test_mode_field_distinguishes_counts_and_lists(self):
        self.assertEqual(parse_modes(" 15 "), 15)
        self.assertEqual(parse_modes("[6]"), [6])
        self.assertEqual(parse_modes("1, 4, 6"), [1, 4, 6])
        for invalid in ("", "0", "1, 1", "[1, -3]", "1.5", "range(4)", "[2"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_modes(invalid)

    def test_residual_keeps_corners_and_statistics_use_common_support(self):
        x = np.arange(-3, 4)
        y = np.arange(-2, 3)
        z = np.full((y.size, x.size), 5e-9)
        z[0, 0] = 4e-9
        z[2, 3] = np.nan
        surface = {"x": x, "y": y, "z": z, "meta": {"average": "radial"}}
        fit, residual = fit_surfaces(surface, "fit_polynomial", {"basis": "zernike_circular", "modes": [1]})
        self.assertTrue(np.isnan(fit["z"][0, 0]))
        self.assertTrue(np.isnan(residual["z"][2, 3]))
        self.assertEqual(residual["z"][0, 0], z[0, 0])
        self.assertEqual(residual["meta"]["average"], "radial")
        count, finite, rows = fit_statistics(surface, fit, residual)
        self.assertEqual((count, finite), (12, 34))
        np.testing.assert_allclose(rows, 0, atol=1e-14)

    def test_statistics_use_the_first_and_99th_percentiles(self):
        surface = {"z": np.arange(100).reshape(10, 10) * 1e-9}
        _, _, rows = fit_statistics(surface, surface, surface)
        np.testing.assert_allclose([row[:2] for row in rows], [[99, 97.02]] * 3)

    def test_summary_ignores_missing_heights_and_handles_empty_coverage(self):
        values = np.array([0, np.nan, 2e-9])
        self.assertEqual(format_height_statistics(values), "PV 2 nm · PV99–1 1.96 nm · RMS 1 nm")
        self.assertEqual(format_height_statistics(np.full((2, 2), np.nan)), "PV — · PV99–1 — · RMS —")

    def test_script_uses_the_standard_reader_and_replays_selected_export(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "upstream.h5"
            output = Path(directory) / "residual.h5"
            x, y = np.arange(10, 17), np.arange(20, 25)
            z = (x[None, :] + y[:, None]) * 1e-9
            z[2, 3] = np.nan
            io.write_height_profile(source, {"x": x, "y": y, "z": z})
            profile = io.read_height_profile(source)
            function = "fit_polynomial"
            arguments = {"basis": "zernike_circular", "modes": [1, 2, 3]}
            _, residual = fit_surfaces(profile, function, arguments)
            expected = np.where(np.isnan(residual["z"]), 0, residual["z"])
            script = fitting_script(source, function, arguments, "residual", output, fill_nan=True)
            with (patch("dabam2d.viz.plot_height_profile") as plot,
                  patch("dabam2d.viz.plot_polynomial_coefficients") as coefficients,
                  patch("dabam2d.viz.show")):
                plot.return_value = None, Mock()
                exec(compile(script, "<widget replay>", "exec"), {})
            replay = read_saved_surface(output)
            np.testing.assert_array_equal(replay["x"], profile["x"])
            np.testing.assert_array_equal(replay["y"], profile["y"])
            np.testing.assert_allclose(replay["z"], expected)
            self.assertEqual(plot.call_count, 3)
            coefficients.assert_called_once()
