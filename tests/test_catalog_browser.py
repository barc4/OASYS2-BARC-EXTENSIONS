from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from AnyQt.QtCore import Qt
from AnyQt.QtTest import QTest
from AnyQt.QtWidgets import QMessageBox
from orangewidget.tests.base import WidgetTest

from dabam2d import io, viz
from dabam2d.catalog import build_catalog
from dabam2d.metadata import DabamMetadata
from oasys2.widget.util.widget_objects import OasysThicknessErrorsData
from orangecontrib.barc.dabam2d.utils.surface_recipe import Dabam2DSurfaceData
from orangecontrib.barc.dabam2d.widgets.extension.ow_catalog_browser import OFFICIAL_CATALOG, OWDabam2DCatalogBrowser
from orangecontrib.barc.dabam2d.widgets.extension.ow_slice import OWDabam2DSlice


class BrowserTests(WidgetTest):
    def setUp(self):
        super().setUp()
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        for optic, pitch in (("mirror", 0.01), ("lens", 0.001)):
            x, y = np.arange(6) * pitch, np.arange(4) * pitch
            z = y[:, None] + x
            z[0, 0] = np.nan
            io.write_height_profile(self.folder / f"{optic}.h5", dict(x=x, y=y, z=z),
                                    dabam=DabamMetadata(OPTIC=optic, RM=-0.1, FACILITY="A & B"))
        build_catalog(self.folder)
        self.source = str(self.folder / "dabam2d-summary.json")
        self.widget = self.create_widget(OWDabam2DCatalogBrowser, stored_settings={
            "local": True, "catalog_path": self.source, "output_path": "", "automatic_name": True,
        })
        self.errors = []
        self.widget._show_error = self.errors.append

    def wait(self):
        for _ in range(250):
            QTest.qWait(10)
            if self.widget._watcher is None:
                break
        self.assertIsNone(self.widget._watcher)
        self.assertFalse(self.errors, self.errors)

    def test_select_retrieve_replay_send_and_invalidate(self):
        w = self.widget
        w.show()
        self.assertEqual(w._table.rowCount(), 0)
        w._database_button.click()
        self.wait()
        self.assertEqual(w._table.rowCount(), 2)
        w._table.sortItems(6, Qt.DescendingOrder)
        w._table.selectRow(0)
        self.assertEqual(w._entry["OPTIC"], "mirror")
        self.assertTrue(w._metadata.isReadOnly())
        self.assertFalse(hasattr(w, "_editor"))
        self.assertIn("A & B", w._metadata.toPlainText())
        self.assertIsNone(w._profile)
        self.assertFalse(w._save.isEnabled())
        w._retrieve.click()
        self.wait()
        self.assertEqual(w.output_path, "mirror.h5")
        self.assertEqual(w._tabs.currentWidget(), w._image_tab)
        self.assertEqual(w._image.getActiveImage().getColormap().getName(), "viridis")
        for plot in (w._x_slope, w._y_slope):
            self.assertEqual(plot.getActiveImage().getColormap().getName(), "RdBu_r")
        w.output_path = str(self.folder / "export.h5")
        w._edited()
        w._save.click()
        surface = self.get_output(w.Outputs.surface_data)
        thickness = self.get_output(w.Outputs.thickness_errors_data)
        self.assertIs(type(surface), Dabam2DSurfaceData)
        self.assertEqual(surface.dabam, w._profile["dabam"])
        self.assertIs(type(thickness), OasysThicknessErrorsData)
        self.assertEqual(thickness.thickness_error_profile_data_files, [surface.surface_data_file])
        slicer = self.create_widget(OWDabam2DSlice)
        self.send_signal(slicer.Inputs.surface_data, surface, widget=slicer)
        np.testing.assert_array_equal(slicer._surface["z"], surface.zz)
        self.send_signal(slicer.Inputs.surface_data, None, widget=slicer)
        self.assertIsNone(slicer._surface)
        saved = io.read_height_profile(w.output_path, center=False)
        self.assertEqual(saved["dabam"], w._profile["dabam"])
        w.output_path = str(self.folder / "replay.h5")
        w._edited()
        with patch.object(viz, "plot_height_profile"), patch.object(viz, "show"):
            namespace = {}
            exec(w._script.get_code(), namespace)
        replay = io.read_height_profile(w.output_path, center=False)
        self.assertEqual(replay["dabam"], saved["dabam"])
        for key, array in zip("xyz", (surface.xx, surface.yy, surface.zz)):
            np.testing.assert_array_equal(saved[key], array)
            np.testing.assert_array_equal(replay[key], array)
            np.testing.assert_array_equal(namespace["profile"][key], array)
        w._table.selectRow(1)
        self.assertFalse(w._save.isEnabled())
        self.assertIsNone(self.get_output(w.Outputs.surface_data))
        self.assertIsNone(self.get_output(w.Outputs.thickness_errors_data))
        w._retrieve.click()
        self.wait()
        self.assertEqual(w.output_path, str(self.folder / "replay.h5"))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            w._save.click()
        self.assertIsNone(self.get_output(w.Outputs.surface_data))
        self.assertEqual(io.read_height_profile(w.output_path)["dabam"].OPTIC, "mirror")

    def test_replace_nan_only_on_export(self):
        w = self.widget
        w.retrieve_database()
        self.wait()
        w._table.selectRow(0)
        w.retrieve_profile()
        self.wait()
        self.assertFalse(w.fill_nan)
        w.output_path = str(self.folder / "filled.h5")
        w.controls.fill_nan.click()
        w._save.click()
        expected = np.nan_to_num(w._profile["z"])
        self.assertTrue(np.isnan(w._profile["z"][0, 0]))
        np.testing.assert_array_equal(self.get_output(w.Outputs.surface_data).zz, expected)
        saved = io.read_height_profile(w.output_path, center=False)
        np.testing.assert_array_equal(saved["z"], expected)
        self.assertEqual(saved["dabam"], w._profile["dabam"])
        w.output_path = str(self.folder / "replay.h5")
        w._edited()
        with patch.object(viz, "plot_height_profile"), patch.object(viz, "show"):
            exec(w._script.get_code(), {})
        np.testing.assert_array_equal(io.read_height_profile(w.output_path)["z"], expected)

    def test_bounds_and_reset(self):
        w = self.widget
        w.retrieve_database()
        self.wait()
        check, optic = w._fields["optic"]
        check.setChecked(True)
        optic.setCurrentText("lens")
        check, low, high = w._fields["rm"]
        check.setChecked(True)
        w.apply_filters()
        self.assertIsInstance(self.errors.pop(), ValueError)
        high.setText("-1e-1")
        w.apply_filters()
        self.assertEqual(w._table.rowCount(), 1)
        self.assertIn("rm=(None, -0.1)", w._script.get_code())
        low.setText("0")
        w.apply_filters()
        self.assertIsInstance(self.errors.pop(), ValueError)
        w.reset_filters()
        self.assertEqual(w._table.rowCount(), 2)
        self.assertFalse(w._retrieve.isEnabled())

    @patch("orangecontrib.barc.dabam2d.widgets.extension.ow_catalog_browser.load_catalog")
    def test_explicit_retrieval_only(self, load):
        w = self.widget
        w.catalog_path = "https://example.org/catalog.json"
        w.retrieve_database()
        self.assertIsInstance(self.errors.pop(), ValueError)
        w._official.click()
        load.assert_not_called()
        load.return_value = {"profiles": []}
        w.retrieve_database()
        self.wait()
        load.assert_called_once_with(OFFICIAL_CATALOG)

    def test_reopen_and_mismatched_profile(self):
        w = self.widget
        w.output_path = str(self.folder / "custom.h5")
        w._edited()
        settings = w.settingsHandler.pack_data(w)
        restored = self.create_widget(OWDabam2DCatalogBrowser, stored_settings=settings)
        self.assertEqual(restored.output_path, w.output_path)
        self.assertFalse(restored.automatic_name)
        self.assertTrue(restored._local.isChecked())
        self.assertEqual(restored.catalog_path, self.source)
        self.assertIsNone(restored._watcher)
        self.assertFalse(restored._save.isEnabled())
        w.retrieve_database()
        self.wait()
        w._table.selectRow(0)
        w._entry["WIDTH"] = 1.
        with self.assertRaisesRegex(ValueError, "width"):
            w._preview(io.read_height_profile(self.folder / w._entry["path"], center=False))
        self.assertFalse(w._save.isEnabled())

    def test_lens_and_mirror_use_file_reader_labels(self):
        w = self.widget
        w.retrieve_database()
        self.wait()
        for row in range(2):
            w._table.selectRow(row)
            w.retrieve_profile()
            self.wait()
            self.assertEqual(w._image.getGraphTitle(), "Height [m]")
            for axis, plot in (("X", w._x_slope), ("Y", w._y_slope)):
                label = f"{axis} slope [µrad]"
                self.assertEqual(plot.getGraphTitle(), label)
                self.assertIn(label, w._metadata.toPlainText())

    @patch("orangecontrib.barc.dabam2d.widgets.extension.ow_catalog_browser.load_catalog")
    def test_build_date_tracks_loaded_catalog(self, load):
        w = self.widget
        self.assertEqual(w._build_date.text(), "")
        load.return_value = {"profiles": [], "statistics": {"build_date": "2026-12-16T12:19:32+00:00"}}
        w.retrieve_database()
        self.wait()
        w.reset_filters()
        self.assertEqual(w._build_date.text(), "Database built 2026-12-16 12:19:32 UTC")
        w._official.click()
        self.assertEqual(w._build_date.text(), "")
        for stats in (None, {"build_date": "invalid"}):
            load.return_value = {"profiles": [], "statistics": stats}
            w.retrieve_database()
            self.wait()
            self.assertEqual(w._build_date.text(), "Database build date unavailable")
