from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from orangewidget.tests.base import WidgetTest

from dabam2d import io
from oasys2.widget.util.widget_objects import OasysThicknessErrorsData
from orangecontrib.barc.dabam2d.utils.surface_recipe import Dabam2DSurfaceData, SurfaceRecipe
from orangecontrib.barc.dabam2d.widgets.extension.ow_profile_blender import OWDabam2DProfileBlender
from orangecontrib.barc.dabam2d.widgets.extension.ow_surface_file_reader import OWDabam2DSurfaceFileReader
from orangecontrib.barc.dabam2d.widgets.extension.ow_surface_filtering import OWDabam2DSurfaceFiltering
from orangecontrib.barc.dabam2d.widgets.extension.ow_surface_fitting import OWDabam2DSurfaceFitting


class SurfaceOutputTests(WidgetTest):
    @patch("AnyQt.QtWidgets.QMessageBox.critical", side_effect=AssertionError("Widget error"))
    def test_save_and_send(self, critical):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "input.h5"
            x, y = np.arange(41) * 1e-5, np.arange(31) * 1e-5
            z = 1e-9 * np.sin(1e5 * x + 2e4 * y[:, None])
            io.write_height_profile(source, dict(x=x, y=y, z=z))
            reader = self.create_widget(OWDabam2DSurfaceFileReader)
            reader.file_path = str(source)
            reader.load_surface()
            original = self.check_outputs(reader, Path(directory) / "reader.h5")
            for cls in (OWDabam2DProfileBlender, OWDabam2DSurfaceFitting, OWDabam2DSurfaceFiltering):
                with self.subTest(widget=cls.name):
                    widget = self.create_widget(cls)
                    self.send_signal(widget.Inputs.surface_data, original, widget=widget)
                    self.check_outputs(widget, Path(directory) / (cls.name + ".h5"))
                    self.send_signal(widget.Inputs.surface_data, None, widget=widget)

    def check_outputs(self, widget, path):
        widget.output_path = str(path)
        widget.save_surface()
        surface = self.get_output(widget.Outputs.surface_data, widget=widget)
        thickness = self.get_output(widget.Outputs.thickness_errors_data, widget=widget)
        self.assertIs(type(surface), Dabam2DSurfaceData)
        self.assertIsInstance(surface.recipe, SurfaceRecipe)
        self.assertIs(type(thickness), OasysThicknessErrorsData)
        self.assertEqual(surface.surface_data_file, str(path))
        self.assertEqual(thickness.thickness_error_profile_data_files, [str(path)])
        saved = io.read_height_profile(path, center=False)
        for key, values in zip("xyz", (surface.xx, surface.yy, surface.zz)):
            np.testing.assert_array_equal(values, saved[key])
        return surface
