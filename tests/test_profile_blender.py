from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from orangewidget.tests.base import WidgetTest

from dabam2d import io, viz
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
        blender._tabs.setCurrentWidget(blender._script_tab)
        batch_script = loader._script.get_code().strip()
        batch_body = batch_script.split("\n\n", 1)[1]
        blend_script = blender._script.get_code()
        self.assertIn(batch_body + "\n\nblend = sum_profiles(profiles, domain='intersection')", blend_script)
        self.assertEqual(blend_script.count("for path in paths:"), 1)
        blender._tabs.setCurrentIndex(0)
        signal = blender.Inputs.surface_data
        for connection, height in ((1, 10.), (2, 100.), (1, 20.)):
            path = self.directory / f"connected-{connection}.h5"
            values = np.full(z.shape, height)
            io.write_height_profile(path, {"x": x, "y": y, "z": values}, overwrite=True)
            surface = OasysSurfaceData(xx=x, yy=y, zz=values, surface_data_file=str(path))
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

        blender.show()
        blender._tabs.setCurrentIndex(0)
        self.process_events()
        bounds = (*blender._image.getGraphXLimits(), *blender._image.getGraphYLimits())
        for tab, plot in ((blender._x_slope_tab, blender._x_slope),
                          (blender._y_slope_tab, blender._y_slope)):
            blender._tabs.setCurrentWidget(tab)
            self.process_events()
            np.testing.assert_allclose(
                (*plot.getGraphXLimits(), *plot.getGraphYLimits()), bounds,
            )
            self.assertEqual(plot.getActiveImage().getColormap().getName(), "RdBu_r")

        blender._tabs.setCurrentWidget(blender._script_tab)
        for mode, domain in enumerate(("intersection", "union")):
            blender.range_mode = mode
            blender._invalidate()
            script = blender._script.get_code()
            self.assertIn(f"domain={domain!r}", script)
            namespace = {}
            with patch.object(viz, "plot_height_profile") as plot, patch.object(viz, "show") as show:
                exec(script, namespace)
            plot.assert_called_once_with(namespace["blend"], aspect_ratio=False)
            show.assert_called_once_with()
            saved = read_saved_surface(blender.output_path)
            for key, values in blender._blend().items():
                np.testing.assert_array_equal(namespace["blend"][key], values)
                if key in saved:
                    np.testing.assert_array_equal(saved[key], values)

        loader.flip_x = False
        loader._adjustments_changed()
        self.assertIsNone(self.get_output(loader.Outputs.surface_batch, widget=loader))

    def test_blender_script_uses_saved_path_even_when_connected_arrays_differ(self):
        blender = self.create_widget(OWDabam2DProfileBlender)
        blender.output_path = ""
        axis = np.arange(2.)
        heights = np.ones((2, 2))
        path = self.directory / "filtered.h5"
        io.write_height_profile(path, {"x": axis, "y": axis, "z": heights})
        signal = blender.Inputs.surface_data
        live = OasysSurfaceData(xx=axis, yy=axis, zz=2 * heights, surface_data_file=str(path))
        self.send_signal(signal, live, widget=blender)
        blender._tabs.setCurrentWidget(blender._script_tab)
        script = blender._script.get_code()
        self.assertIn(repr(str(path)), script)
        namespace = {}
        with patch.object(viz, "plot_height_profile"), patch.object(viz, "show"):
            exec(script, namespace)
        np.testing.assert_array_equal(namespace["blend"]["z"], heights)
        np.testing.assert_array_equal(blender._blend()["z"], 2 * heights)

        self.send_signal(signal, OasysSurfaceData(xx=axis, yy=axis, zz=heights), widget=blender)
        self.assertIn("Use Save and Send", blender._script.get_code())

    def test_batch_preview_tracks_selected_file_and_script_replays_batch(self):
        loader = self.create_widget(OWDabam2DBatchLoader)
        loader.show()
        x, y = np.arange(4.), np.arange(3.)
        z = x + 3 * y[:, None]
        paths = [self.directory / name for name in ("first.h5", "second.h5")]
        for multiplier, path in enumerate(paths, 1):
            io.write_height_profile(path, {"x": x, "y": y, "z": multiplier * z})
        loader.file_paths = [str(path) for path in paths]
        loader.height_scale = 2.
        loader.flip_x = True
        loader._refresh_files()
        loader._load.click()
        batch = self.get_output(loader.Outputs.surface_batch, widget=loader)

        namespace = {}
        script = loader._script.get_code()
        self.assertIn("\nprofiles = []\nfor path in paths:", script)
        self.assertNotIn("plot", script)
        exec(script, namespace)
        self.assertEqual(len(namespace["profiles"]), len(batch))
        for profile, surface in zip(namespace["profiles"], batch):
            for key, array in (("x", surface.xx), ("y", surface.yy), ("z", surface.zz)):
                np.testing.assert_array_equal(profile[key], array)

        for row, expected in ((0, -2e6), (1, -4e6)):
            loader._files.setCurrentRow(row)
            loader._tabs.setCurrentIndex(0)
            self.process_events()
            image_limits = (*loader._image.getGraphXLimits(), *loader._image.getGraphYLimits())
            for tab, plot in ((loader._x_slope_tab, loader._x_slope),
                              (loader._y_slope_tab, loader._y_slope)):
                loader._tabs.setCurrentWidget(tab)
                self.process_events()
                np.testing.assert_allclose(
                    (*plot.getGraphXLimits(), *plot.getGraphYLimits()), image_limits,
                )
                self.assertEqual(plot.getActiveImage().getColormap().getName(), "RdBu_r")
            np.testing.assert_allclose(loader._x_slope.getActiveImage().getData(), expected)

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
