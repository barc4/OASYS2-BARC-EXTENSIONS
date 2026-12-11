from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from orangewidget.tests.base import WidgetTest

from dabam2d import io
from oasys2.widget.util.widget_objects import OasysSurfaceData
from orangecontrib.barc.dabam2d.utils.surface_fitting import read_saved_surface
from orangecontrib.barc.dabam2d.widgets.extension.ow_batch_loader import OWDabam2DBatchLoader
from orangecontrib.barc.dabam2d.widgets.extension.ow_profile_blender import OWDabam2DProfileBlender


class ProfileBlenderTests(WidgetTest):
    def setUp(self):
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def test_batch_and_individual_surfaces_and_files_can_be_blended_and_sent(self):
        loader = self.create_widget(OWDabam2DBatchLoader)
        blender = self.create_widget(OWDabam2DProfileBlender)
        x, y = np.array([-1., 0., 1.]), np.array([-1., 1.])
        z = np.arange(6.).reshape(2, 3)
        sources = [self.directory / "first.h5", self.directory / "second.h5"]
        for index, source in enumerate(sources):
            io.write_height_profile(source, {"x": x, "y": y, "z": z + index})

        loader.file_paths = [str(path) for path in sources]
        loader.height_scale = 2.
        loader.flip_x = True
        loader._refresh_files()
        loader._load.click()
        batch = self.get_output(loader.Outputs.surface_batch, widget=loader)
        self.assertEqual(len(batch), 2)
        np.testing.assert_array_equal(batch[0].zz, 2 * z[:, ::-1])
        np.testing.assert_array_equal(batch[1].zz, 2 * (z[:, ::-1] + 1))
        self.assertEqual(batch[1].recipe.source_path, str(sources[1]))

        self.send_signal(blender.Inputs.surface_batch, batch, widget=blender)
        signal = blender.Inputs.surface_data
        for connection, height in ((1, 10.), (2, 100.), (1, 20.)):
            surface = OasysSurfaceData(xx=x, yy=y, zz=np.full(z.shape, height))
            self.send_signal(signal, surface, connection, widget=blender)
        self.send_signal(signal, None, 2, widget=blender)

        direct = self.directory / "offset.h5"
        io.write_height_profile(direct, {"x": x + 1, "y": y, "z": np.full(z.shape, 3.)})
        with patch(
            "orangecontrib.barc.dabam2d.widgets.extension.ow_profile_blender.QFileDialog.getOpenFileNames",
            return_value=([str(direct)], ""),
        ):
            blender._select_files()
        blender.output_path = str(self.directory / "sum.h5")
        blender._save.click()
        sent = self.get_output(blender.Outputs.surface_data, widget=blender)
        expected = 4 * z[:, 1::-1] + 2 + 20 + 3
        np.testing.assert_array_equal(sent.xx, [0., 1.])
        np.testing.assert_array_equal(sent.yy, y)
        np.testing.assert_array_equal(sent.zz, expected)
        np.testing.assert_array_equal(read_saved_surface(sent.surface_data_file)["z"], expected)
        self.assertIn("Δx = 1 m", blender._summary.text())

        loader.flip_x = False
        loader._adjustments_changed()
        self.assertIsNone(self.get_output(loader.Outputs.surface_batch, widget=loader))

    def test_batch_failure_does_not_send_partial_results(self):
        loader = self.create_widget(OWDabam2DBatchLoader)
        source = self.directory / "valid.h5"
        io.write_height_profile(source, {"x": [0., 1.], "y": [0., 1.], "z": np.ones((2, 2))})
        loader.file_paths = [str(source), str(self.directory / "missing.h5")]
        loader._refresh_files()
        with patch.object(loader, "_show_error") as show_error:
            loader._load.click()
        self.assertIn("missing.h5", str(show_error.call_args.args[0]))
        self.assertIsNone(self.get_output(loader.Outputs.surface_batch, widget=loader))
