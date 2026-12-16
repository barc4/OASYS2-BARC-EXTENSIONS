"""Filter an OASYS surface and send one frequency component."""

from pathlib import Path

import numpy
from AnyQt.QtCore import Qt
from AnyQt.QtGui import QFontDatabase, QFontMetrics
from AnyQt.QtWidgets import QFileDialog, QLabel, QMessageBox, QPlainTextEdit, QScrollArea, QSplitter
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from orangewidget import gui
from orangewidget.settings import Setting
from orangewidget.widget import Input, Output
from silx.gui.colors import Colormap

from dabam2d import io, spectral, viz
from oasys2.canvas.util.canvas_util import add_widget_parameters_to_module
from oasys2.widget import gui as oasysgui
from oasys2.widget.gui import Styles
from oasys2.widget.util.widget_objects import OasysSurfaceData, OasysThicknessErrorsData
from oasys2.widget.widget import OWWidget
from orangecontrib.shadow4.util.python_script import PythonScript

from ...utils.surface_filtering import (
    FILTER_MODES, SPECTRUM_COLORS, SURFACE_LABELS, filter_parameters, filter_surfaces, filtering_script,
)
from ...utils.surface_fitting import read_saved_surface
from ...utils.surface_recipe import Dabam2DSurfaceData, SurfaceRecipe
from ...utils.surface_statistics import format_height_statistics, height_statistics
from .._geometry import Dabam2DWindowGeometry
from .ow_surface_file_reader import OWDabam2DSurfaceFileReader, _SurfaceMap, _percentile_limits


class OWDabam2DSurfaceFiltering(Dabam2DWindowGeometry, OWWidget):
    name = "Surface Filtering"
    id = "barc_dabam2d_surface_filtering"
    description = "Analyze spatial frequencies and send a low-pass or high-pass surface"
    icon = "icons/sound-setting.png"
    priority = 1.6
    keywords = ["dabam2d", "surface", "filter", "spectrum", "psd", "frequency"]

    class Inputs:
        surface_data = Input("Surface Data", OasysSurfaceData, default=True, auto_summary=False)

    class Outputs:
        surface_data = Output("Surface Data", OasysSurfaceData, default=True, auto_summary=False)
        thickness_errors_data = Output("Thickness Errors Data", OasysThicknessErrorsData, auto_summary=False)

    CONTROL_AREA_WIDTH = OWDabam2DSurfaceFileReader.CONTROL_AREA_WIDTH
    METHODS = ("Gaussian", "Butterworth", "Ideal", "Erf")

    settings_version = 3

    @classmethod
    def migrate_settings(cls, settings, version):
        super().migrate_settings(settings, version)
        if version < 3:
            settings["savedWidgetGeometry"] = None

    method = Setting(0)
    period_x_um = Setting(100.0)
    separate_y = Setting(False)
    period_y_um = Setting(100.0)
    order = Setting(4)
    output_kind = Setting(0)
    output_path = Setting("dabam2d_metrology_filtered.h5")
    fill_nan = Setting(False)

    def __init__(self):
        super().__init__()
        self._surface = None
        self._source_path = None
        self._filtered = None

        self.controlArea.setMinimumWidth(self.CONTROL_AREA_WIDTH - 40)
        sidebar = self.controlArea
        while sidebar.parentWidget() is not None and sidebar.parentWidget() is not self:
            if isinstance(sidebar, QScrollArea) or isinstance(sidebar.parentWidget(), QSplitter):
                sidebar.setMinimumWidth(self.CONTROL_AREA_WIDTH)
                break
            sidebar = sidebar.parentWidget()

        button_box = oasysgui.widgetBox(
            self.controlArea, "", addSpace=False, orientation="horizontal", width=390,
        )
        self._filter_button = gui.button(button_box, self, "Filter", callback=self.filter_surface)
        self._filter_button.setStyleSheet(Styles.button_blue)

        input_box = oasysgui.widgetBox(self.controlArea, "Input")
        self._source_label = QLabel("No surface connected")
        self._source_label.setTextFormat(Qt.PlainText)
        self._source_label.setWordWrap(True)
        input_box.layout().addWidget(self._source_label)

        controls = oasysgui.widgetBox(self.controlArea, "Filtering")
        gui.comboBox(controls, self, "method", label="Method", items=list(self.METHODS),
                     orientation="horizontal", callback=self._settings_changed)
        oasysgui.lineEdit(
            controls, self, "period_x_um", "Cutoff period [µm]", valueType=float,
            orientation="horizontal", callback=self._settings_changed,
        )
        gui.checkBox(controls, self, "separate_y", "Separate Y cutoff", callback=self._settings_changed)
        self._y_box = oasysgui.widgetBox(controls)
        oasysgui.lineEdit(
            self._y_box, self, "period_y_um", "Y cutoff period [µm]", valueType=float,
            orientation="horizontal", callback=self._settings_changed,
        )
        self._order_box = oasysgui.widgetBox(controls)
        order_field = oasysgui.widgetBox(None, orientation="horizontal")
        oasysgui.lineEdit(order_field, self, "order", valueType=int, callback=self._settings_changed)
        self._order_label = QLabel("Order")
        OWDabam2DSurfaceFileReader._form(self._order_box).addRow(self._order_label, order_field)

        output = oasysgui.widgetBox(self.controlArea, "Output")
        gui.comboBox(output, self, "output_kind", label="Surface", items=list(SURFACE_LABELS[1:]),
                     orientation="horizontal", callback=self._update_script)
        path_row = oasysgui.widgetBox(None, orientation="horizontal")
        oasysgui.lineEdit(path_row, self, "output_path", callback=self._update_script)
        gui.button(path_row, self, "…", callback=self._select_output, width=30, autoDefault=False)
        OWDabam2DSurfaceFileReader._form(output).addRow("File path", path_row)
        gui.checkBox(output, self, "fill_nan", "Replace NaNs with zero on export", callback=self._update_script)
        self._save_button = gui.button(
            output, self, "Save and Send", callback=self.save_surface, autoDefault=False,
        )

        self._summary = QLabel()
        self._summary.setWordWrap(True)
        self.controlArea.layout().addWidget(self._summary)
        gui.rubber(self.controlArea)

        self._tabs = oasysgui.tabWidget(self.mainArea)
        self._maps = [self._add_map_tab(label) for label in SURFACE_LABELS]
        spectrum_tab = oasysgui.createTabPage(self._tabs, "Spectrum")
        self._figure = Figure(layout="constrained")
        self._canvas = FigureCanvasQTAgg(self._figure)
        spectrum_tab.layout().addWidget(self._canvas)

        results_tab = oasysgui.createTabPage(self._tabs, "Results")
        self._results = QPlainTextEdit()
        self._results.setReadOnly(True)
        self._results.setLineWrapMode(QPlainTextEdit.NoWrap)
        results_font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        metrics = QFontMetrics(results_font)
        if metrics.horizontalAdvance("i") != metrics.horizontalAdvance("W"):
            results_font.setFamilies(["Menlo", "DejaVu Sans Mono", "Consolas", "Courier New"])
        self._results.setFont(results_font)
        results_tab.layout().addWidget(self._results)

        script_tab = oasysgui.createTabPage(self._tabs, "Python Script")
        self._script = PythonScript()
        script_tab.layout().addWidget(self._script)
        self._settings_changed()

    def _add_map_tab(self, label):
        tab = oasysgui.createTabPage(self._tabs, label)
        plot = _SurfaceMap()
        tab.layout().addWidget(plot)
        return plot

    @Inputs.surface_data
    def set_surface_data(self, data):
        self._surface = None
        self._source_path = None
        self._maps[0].clear()
        self._maps[0].setGraphTitle("")
        self._source_label.setToolTip("")
        self.Outputs.surface_data.send(None)
        self.Outputs.thickness_errors_data.send(None)
        if data is not None:
            try:
                if data.surface_data_file:
                    self._source_path = Path(data.surface_data_file).expanduser().absolute()
                surface = {"x": data.xx, "y": data.yy, "z": data.zz}
                if any(value is None for value in surface.values()):
                    if self._source_path is None:
                        raise ValueError("The input contains neither arrays nor a saved surface path.")
                    surface = read_saved_surface(self._source_path)
                surface = {key: numpy.array(surface[key], copy=True) for key in ("x", "y", "z")}
                surface["meta"] = dict(getattr(data, "meta", None) or {})
                self._draw_map(self._maps[0], surface, "Profile")
                self._surface = surface
            except (OSError, KeyError, TypeError, ValueError) as error:
                self._source_label.setText("Surface unavailable")
                self._settings_changed()
                self._summary.setText(str(error))
                return

        if self._source_path is not None:
            self._source_label.setText(self._source_path.name)
            self._source_label.setToolTip(str(self._source_path))
        elif self._surface is not None:
            self._source_label.setText("Connected surface (no saved HDF5)")
        else:
            self._source_label.setText("No surface connected")
        self._tabs.setCurrentIndex(0)
        self._settings_changed()

    def _parameters(self):
        return filter_parameters(
            self.METHODS[self.method].lower(), self.period_x_um,
            self.period_y_um if self.separate_y else None, self.order,
        )

    def _settings_changed(self):
        self._y_box.setVisible(self.separate_y)
        method = self.METHODS[self.method]
        self._order_box.setVisible(method in ("Butterworth", "Erf"))
        self._order_label.setText("Transition width [bins]" if method == "Erf" else "Order")
        self._filtered = None
        for plot in self._maps[1:]:
            plot.clear()
            plot.setGraphTitle("")
        self._figure.clear()
        self._canvas.draw_idle()
        self._results.clear()
        self._summary.setText("Ready to filter" if self._surface is not None else "No surface connected")
        self._update_script()

    def _output_file(self):
        if not self.output_path.strip():
            return None
        path = Path(self.output_path.strip()).expanduser().absolute()
        return path if path.suffix else path.with_suffix(".h5")

    def _update_script(self):
        enabled = self._surface is not None
        try:
            arguments = self._parameters()
        except ValueError as error:
            self._summary.setText(str(error))
            self._script.set_code(f"# {error}\n")
            enabled = False
        else:
            output = self._output_file()
            if output is not None and self._source_path is not None and output.resolve() == self._source_path.resolve():
                self._script.set_code("# Choose a different output path to preserve the upstream input.\n")
            else:
                self._script.set_code(filtering_script(
                    self._source_path, arguments, FILTER_MODES[self.output_kind],
                    output, self.fill_nan,
                ))
        self._filter_button.setEnabled(enabled)
        self._save_button.setEnabled(enabled)

    @staticmethod
    def _draw_map(plot, surface, label):
        values = surface["z"] * 1e9
        vmin, vmax = _percentile_limits(values)
        plot.clear()
        OWDabam2DSurfaceFileReader._draw_map(
            plot, surface["x"] * 1e3, surface["y"] * 1e3, values, f"{label} [nm]",
            colormap=Colormap(name="viridis", vmin=vmin, vmax=vmax),
        )
        plot.setGraphXLabel("X [mm]")
        plot.setGraphYLabel("Y [mm]")

    def _current_filter(self):
        if self._surface is None:
            raise ValueError("Connect a surface first.")
        if self._filtered is None:
            lowpass, highpass = filter_surfaces(self._surface, self._parameters())
            surfaces = (self._surface, lowpass, highpass)
            spectra = tuple(spectral.psd_radial(surface) for surface in surfaces)
            for plot, surface, label in zip(self._maps[1:], surfaces[1:], SURFACE_LABELS[1:]):
                self._draw_map(plot, surface, label)

            self._figure.clear()
            axes = tuple(self._figure.subplots(2, 1, sharex=True, height_ratios=(2, 1)))
            for spectrum, label, color in zip(spectra, SURFACE_LABELS, SPECTRUM_COLORS):
                viz.plot_psd_curve(spectrum, show_cumulative=True, ax=axes, label=label, color=color)
            axes[0].legend()
            self._canvas.draw_idle()
            self._show_results(surfaces)
            self._filtered = lowpass, highpass
        return self._filtered

    def _show_results(self, surfaces):
        lines = [f"{'Figure [nm]':<14}{'PV':>14}{'PV (P99–P1)':>16}{'RMS':>18}"]
        for label, surface in zip(SURFACE_LABELS, surfaces):
            pv, robust_pv, rms = height_statistics(surface["z"])
            lines.append(f"{label:<14}{pv:>14.6g}{robust_pv:>16.6g}{rms:>18.6g}")
        self._results.setPlainText("\n".join(lines))
        self._summary.setText(format_height_statistics(self._surface["z"]))

    def filter_surface(self):
        try:
            self._current_filter()
            self._tabs.setCurrentIndex(1)
        except (ValueError, TypeError, numpy.linalg.LinAlgError, RuntimeError) as error:
            self._summary.setText(str(error))

    def _select_output(self):
        start = self.output_path
        if not start.strip() and self._source_path is not None:
            suffix = FILTER_MODES[self.output_kind]
            start = str(self._source_path.with_name(f"{self._source_path.stem}_{suffix}.h5"))
        path, _ = QFileDialog.getSaveFileName(
            self, "Save as DABAM2D", start, "HDF5 Files (*.h5 *.hdf5)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if path:
            self.output_path = path
            self.output_path = str(self._output_file())
            self._update_script()

    def save_surface(self):
        try:
            surface = self._current_filter()[self.output_kind]
            if self._output_file() is None:
                self._select_output()
            destination = self._output_file()
            if destination is None:
                return
            if self._source_path is not None and destination.resolve() == self._source_path.resolve():
                raise ValueError("Choose a different output path to preserve the upstream input.")
            if self.fill_nan:
                surface = {**surface, "z": numpy.where(numpy.isnan(surface["z"]), 0.0, surface["z"])}
            try:
                io.write_height_profile(destination, surface)
            except FileExistsError:
                answer = QMessageBox.question(
                    self, "Replace file?", f"Replace {destination}?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    return
                io.write_height_profile(destination, surface, overwrite=True)
            path = str(destination)
            self.Outputs.surface_data.send(Dabam2DSurfaceData(
                xx=surface["x"], yy=surface["y"], zz=surface["z"], surface_data_file=path,
                meta=surface.get("meta"), recipe=SurfaceRecipe(source_path=path, legacy=True),
            ))
            self.Outputs.thickness_errors_data.send(
                OasysThicknessErrorsData(thickness_error_profile_data_files=[path]),
            )
            self.setStatusMessage("Saved and sent")
            self._update_script()
        except (OSError, ValueError, TypeError, numpy.linalg.LinAlgError, RuntimeError) as error:
            QMessageBox.critical(self, "DABAM2D", str(error))
            if self.IS_DEVELOP:
                raise


add_widget_parameters_to_module(__name__)
