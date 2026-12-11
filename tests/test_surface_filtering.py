from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from dabam2d import io, viz
from orangecontrib.barc.dabam2d.utils.surface_filtering import (
    filter_parameters, filter_surfaces, filtering_script,
)
from orangecontrib.barc.dabam2d.utils.surface_fitting import read_saved_surface


class SurfaceFilteringTests(unittest.TestCase):
    def test_filter_settings_convert_micrometres_and_method_specific_order(self):
        parameters = filter_parameters("erf", 100, 200, 6)
        np.testing.assert_allclose(parameters["cutoff_period"], (1e-4, 2e-4))
        self.assertEqual(parameters["order"], 6)
        self.assertNotIn("order", filter_parameters("ideal", 100, None, 6))
        with self.assertRaisesRegex(ValueError, "positive"):
            filter_parameters("gaussian", 100, 0, 4)

    def test_script_replays_selected_output_and_overlays_all_spectra(self):
        axis = np.arange(32) * 10e-6
        rng = np.random.default_rng(42)
        surface = {"x": axis, "y": axis, "z": rng.normal(size=(32, 32)) * 1e-9}
        arguments = filter_parameters("erf", 80, 120, 4)
        lowpass, highpass = filter_surfaces(surface, arguments)
        np.testing.assert_allclose(lowpass["z"] + highpass["z"], surface["z"], atol=1e-24)

        with TemporaryDirectory() as directory:
            source = Path(directory) / "input.h5"
            output = Path(directory) / "highpass.h5"
            io.write_height_profile(source, surface)
            namespace = {}
            with patch.object(viz, "show"):
                exec(filtering_script(source, arguments, "highpass", output, False), namespace)
            np.testing.assert_array_equal(read_saved_surface(output)["z"], highpass["z"])
            for ax in namespace["axes"]:
                self.assertEqual([line.get_label() for line in ax.lines],
                                 ["Profile", "Low-Pass", "High-Pass"])
