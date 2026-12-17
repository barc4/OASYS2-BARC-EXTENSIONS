from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from AnyQt.QtWidgets import QPushButton
from orangewidget.tests.base import WidgetTest

from dabam2d import io, viz
from dabam2d.metadata import DabamMetadata
from oasys2.widget.util.widget_objects import OasysSurfaceData
from orangecontrib.barc.dabam2d.widgets.extension.ow_fractal_surface import OWDabam2DFractalSurface
from orangecontrib.barc.dabam2d.widgets.extension.ow_polynomial_surface import OWDabam2DPolynomialSurface
from orangecontrib.barc.dabam2d.widgets.extension.ow_profile_blender import OWDabam2DProfileBlender
from orangecontrib.barc.dabam2d.widgets.extension.ow_surface_filtering import OWDabam2DSurfaceFiltering
from orangecontrib.barc.dabam2d.widgets.extension.ow_surface_fitting import OWDabam2DSurfaceFitting


class MetadataExportTests(WidgetTest):
    def setUp(self):
        super().setUp()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        critical = patch("AnyQt.QtWidgets.QMessageBox.critical", side_effect=AssertionError("Save failed"))
        critical.start()
        self.addCleanup(critical.stop)

    def export_and_replay(self, widget, record):
        tabs = widget.tabs_control_area
        button = next(b for b in widget.findChildren(QPushButton) if b.text() == "Save and Send")
        tabs.setCurrentIndex(1)
        self.assertFalse(button.isVisibleTo(widget))
        tabs.setCurrentIndex(0)
        self.assertTrue(button.isVisibleTo(widget))
        widget.output_path = str(self.folder / (widget.name + ".h5"))
        widget.save_surface()
        data = self.get_output(widget.Outputs.surface_data, widget=widget)
        self.assertEqual(data.dabam, record)
        self.assertEqual(data.recipe.dabam, record)
        saved = io.read_height_profile(data.surface_data_file, center=False)
        self.assertEqual(saved["dabam"], record)
        widget._tabs.setCurrentWidget(widget._script.parentWidget())
        widget._update_script()
        import matplotlib.pyplot as plt
        with patch.object(viz, "show"):
            exec(widget._script.get_code(), {})
        plt.close("all")
        replay = io.read_height_profile(widget.output_path, center=False)
        self.assertEqual(replay["dabam"], record)
        for key in ("x", "y", "z"):
            np.testing.assert_array_equal(replay[key], saved[key])
        return data

    def test_inherit_edit_and_clear_through_fitting_and_filtering(self):
        x, y = np.arange(10, 41) * 1e-5, np.arange(20, 41) * 1e-5
        z = np.sin(x * 1e5 + y[:, None] * 2e4) * 1e-9
        source = self.folder / "source.h5"
        record = DabamMetadata(OPTIC="mirror", DATA_ORIGIN="experimental", FACILITY="ESRF")
        io.write_height_profile(source, dict(x=x, y=y, z=z), dabam=record)
        signal = OasysSurfaceData(xx=x, yy=y, zz=z, surface_data_file=str(source))
        fit = self.create_widget(OWDabam2DSurfaceFitting)
        self.send_signal(fit.Inputs.surface_data, signal, widget=fit)
        self.assertEqual(fit._editor.record(), record)
        fit._editor.fields["FACILITY"].clear()
        edited = DabamMetadata(OPTIC="mirror", DATA_ORIGIN="experimental")
        output = self.export_and_replay(fit, edited)
        self.assertEqual(io.read_height_profile(source)["dabam"], record)

        filt = self.create_widget(OWDabam2DSurfaceFiltering)
        self.send_signal(filt.Inputs.surface_data, output, widget=filt)
        self.assertEqual(filt._editor.record(), edited)
        filt._editor.set_record(None)
        self.export_and_replay(filt, None)
        self.assertEqual(output.dabam, edited)
        for widget in (fit, filt):
            self.send_signal(widget.Inputs.surface_data, None, widget=widget)
            self.assertIsNone(widget._editor.record())
            self.assertFalse(widget._editor.isEnabled())

    def test_generator_and_blend_metadata_are_independent(self):
        blend = self.create_widget(OWDabam2DProfileBlender)
        for cls in (OWDabam2DPolynomialSurface, OWDabam2DFractalSurface):
            widget = self.create_widget(cls, stored_settings={"size_x_mm": 0.4, "size_y_mm": 0.25})
            self.assertIsNone(widget._editor.record())
            widget.generate()
            record = DabamMetadata(DATA_ORIGIN="synthetic", USER_REFERENCE=widget.name)
            widget._editor.set_record(record)
            data = self.export_and_replay(widget, record)
            self.send_signal(blend.Inputs.surface_data, data, cls.name, widget=blend)
            self.assertIsNone(blend._editor.record())
        record = DabamMetadata(DATA_ORIGIN="hybrid", USER_REFERENCE="New blend")
        blend._editor.set_record(record)
        self.export_and_replay(blend, record)
