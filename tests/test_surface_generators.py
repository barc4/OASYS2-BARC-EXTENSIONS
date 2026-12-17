from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from AnyQt.QtWidgets import QMessageBox
from orangewidget.tests.base import WidgetTest

from dabam2d import io
from orangecontrib.barc.dabam2d.widgets.extension.ow_fractal_surface import OWDabam2DFractalSurface
from orangecontrib.barc.dabam2d.widgets.extension.ow_polynomial_surface import OWDabam2DPolynomialSurface


class SurfaceGeneratorTests(WidgetTest):
    def make_generator(self, cls, **settings):
        widget = self.create_widget(cls, stored_settings=dict(
            size_x_mm=0.4, size_y_mm=0.25, pixel_um=10.0, seed=45, **settings,
        ))
        self.assertIsNone(widget._surface)
        self.assertFalse(widget._save_button.isEnabled())
        self.assertIn("41 × 26", widget._grid_label.text())
        return widget

    @patch.object(QMessageBox, "critical", side_effect=AssertionError("Unexpected widget error"))
    def test_seed_and_replay(self, critical):
        for cls, rms in [(OWDabam2DPolynomialSurface, 50), (OWDabam2DFractalSurface, 2)]:
            with self.subTest(widget=cls.name), TemporaryDirectory() as folder:
                path = Path(folder) / "generated.h5"
                widget = self.make_generator(cls, output_path=str(path))
                widget.generate()
                original = widget._surface["z"].copy()
                self.assertEqual(original.shape, (26, 41))
                np.testing.assert_allclose(original.std() * 1e9, rms)
                widget.generate()
                np.testing.assert_array_equal(original, widget._surface["z"])
                self.assertFalse(path.exists())
                widget.save_surface()
                data = self.get_output(widget.Outputs.surface_data, widget=widget)
                errors = self.get_output(widget.Outputs.thickness_errors_data, widget=widget)
                self.assertEqual(errors.thickness_error_profile_data_files, [str(path)])
                self.assertEqual(data.surface_data_file, str(path))
                np.testing.assert_array_equal(data.zz, original)
                np.testing.assert_array_equal(io.read_height_profile(path)["z"], original)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as question:
                    widget.save_surface()
                    question.assert_called_once()
                self.check_script(widget)
                widget.seed += 1
                widget._changed()
                self.assertFalse(widget._save_button.isEnabled())
                widget.generate()
                self.assertFalse(np.array_equal(original, widget._surface["z"]))

    def check_script(self, widget):
        ns = {}
        with patch("dabam2d.viz.show"), patch("dabam2d.viz.plot_height_profile"), \
                patch("dabam2d.viz.plot_polynomial_coefficients"), patch("dabam2d.viz.plot_psd_curve"):
            exec(widget._script.get_code(), ns)
        for key in ("x", "y", "z"):
            np.testing.assert_array_equal(ns["surface"][key], widget._surface[key])

    @patch.object(QMessageBox, "critical", side_effect=AssertionError("Unexpected widget error"))
    def test_explicit_zernike_and_reopen(self, critical):
        widget = self.make_generator(OWDabam2DPolynomialSurface, basis=2, generation=1,
                                     modes_text="4, 6", coefficients_text="20, -3", output_path="")
        widget.generate()
        self.assertTrue(np.isnan(widget._surface["z"][0, 0]))
        np.testing.assert_allclose(widget._surface["meta"]["coefficients"], [20e-9, -3e-9], atol=1e-22)
        self.check_script(widget)
        widget._fill.click()
        self.assertIsNone(widget._surface)
        saved = widget.settingsHandler.pack_data(widget)
        restored = self.create_widget(OWDabam2DPolynomialSurface, stored_settings=saved)
        self.assertIsNone(restored._surface)
        self.assertEqual(restored.output_path, "")
        restored.generate()
        self.assertEqual(restored._surface["z"][0, 0], 0)
        self.check_script(restored)

    def test_invalid_inputs(self):
        widget = self.make_generator(OWDabam2DPolynomialSurface, generation=1, modes_text="4,6",
                                     coefficients_text="2")
        with patch.object(widget, "_show_error") as error:
            widget.generate()
            error.assert_called_once()
            self.assertFalse(widget._save_button.isEnabled())
        widget = self.make_generator(OWDabam2DFractalSurface, rolloff=-1)
        with patch.object(widget, "_show_error") as error:
            widget.generate()
            error.assert_called_once()
            self.assertFalse(widget._save_button.isEnabled())
