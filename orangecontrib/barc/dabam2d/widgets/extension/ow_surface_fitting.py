"""Fit an OASYS surface and send one fitted or residual map."""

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
from silx.gui.plot import Plot2D

from dabam2d import io, viz
from oasys2.canvas.util.canvas_util import add_widget_parameters_to_module
from oasys2.widget import gui as oasysgui
from oasys2.widget.gui import Styles
from oasys2.widget.util.widget_objects import OasysSurfaceData, OasysThicknessErrorsData
from oasys2.widget.widget import OWWidget
from orangecontrib.shadow4.util.python_script import PythonScript

from ...utils.surface_fitting import fit_statistics, fit_surfaces, fitting_script, parse_modes, read_saved_surface
from ...utils.surface_recipe import Dabam2DSurfaceData, SurfaceRecipe
from ...utils.surface_statistics import format_height_statistics
from .._geometry import Dabam2DWindowGeometry
from .ow_surface_file_reader import OWDabam2DSurfaceFileReader, _three_sigma_limits


class OWDabam2DSurfaceFitting(Dabam2DWindowGeometry, OWWidget):
    name = "Surface Fitting"
    id = "barc_dabam2d_surface_fitting"
    description = "Fit a surface and send either the model or the residual"
    icon = "icons/terrain.png"
    priority = 1.5
    keywords = ["dabam2d", "surface", "fit", "residual", "zernike", "legendre", "chebyshev"]

    class Inputs:
        surface_data = Input("Surface Data", OasysSurfaceData, default=True, auto_summary=False)

    class Outputs:
        surface_data = Output("Surface Data", OasysSurfaceData, default=True, auto_summary=False)
        thickness_errors_data = Output("Thickness Errors Data", OasysThicknessErrorsData, auto_summary=False)

    CONTROL_AREA_WIDTH = OWDabam2DSurfaceFileReader.CONTROL_AREA_WIDTH
    METHODS = ("Projection mean", "Radial mean", "Circular Zernike", "Legendre", "Chebyshev")
    BASES = ("zernike_circular", "legendre", "chebyshev")

    method = Setting(0)
    direction = Setting(2)
    modes_text = Setting("15")
    output_kind = Setting(1)
    output_path = Setting("")
    fill_nan = Setting(False)

    def __init__(self):
        super().__init__()
        self._surface = None
        self._source_path = None
        self._fitted = None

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
        self._fit_button = gui.button(button_box, self, "Fit", callback=self.fit_surface)
        self._fit_button.setStyleSheet(Styles.button_blue)

        input_box = oasysgui.widgetBox(self.controlArea, "Input")
        self._source_label = QLabel("No surface connected")
        self._source_label.setTextFormat(Qt.PlainText)
        self._source_label.setWordWrap(True)
        input_box.layout().addWidget(self._source_label)

        controls = oasysgui.widgetBox(self.controlArea, "Fitting")
        gui.comboBox(controls, self, "method", label="Method", items=list(self.METHODS),
                     orientation="horizontal", callback=self._settings_changed)
        self._direction_box = oasysgui.widgetBox(controls)
        gui.comboBox(self._direction_box, self, "direction", label="Direction",
                     items=["x", "y", "both"], orientation="horizontal", callback=self._settings_changed)
        self._modes_box = oasysgui.widgetBox(controls)
        mode_edit = oasysgui.lineEdit(
            self._modes_box, self, "modes_text", "Modes", valueType=str,
            orientation="horizontal", callback=self._settings_changed,
        )
        mode_edit.setToolTip("15 fits modes 1–15. Use 1, 4, 6 for a list, or [6] for mode 6 alone.")

        output = oasysgui.widgetBox(self.controlArea, "Output")
        gui.comboBox(output, self, "output_kind", label="Surface", items=["Fit", "Residual"],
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
        self._maps = [self._add_map_tab(label) for label in ("Profile", "Fit", "Residual")]
        coefficient_tab = oasysgui.createTabPage(self._tabs, "Coefficients")
        self._coefficient_index = self._tabs.indexOf(coefficient_tab)
        self._figure = Figure(layout="constrained")
        self._canvas = FigureCanvasQTAgg(self._figure)
        coefficient_tab.layout().addWidget(self._canvas)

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
        plot = Plot2D()
        plot.setKeepDataAspectRatio(True)
        plot.getMaskAction().setVisible(False)
        plot.getRoiAction().setVisible(False)
        plot.getColorBarWidget().setVisible(True)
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
                surface["meta"] = getattr(data, "meta", None)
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
        if self.method == 0:
            return "projection_mean", {"axis": ("x", "y", "both")[self.direction]}
        if self.method == 1:
            return "radial_mean", {}
        return "fit_polynomial", {"basis": self.BASES[self.method - 2], "modes": parse_modes(self.modes_text)}

    def _settings_changed(self):
        self._direction_box.setVisible(self.method == 0)
        self._modes_box.setVisible(self.method >= 2)
        self._tabs.setTabVisible(self._coefficient_index, self.method >= 2)
        self._fitted = None
        for plot in self._maps[1:]:
            plot.clear()
            plot.setGraphTitle("")
        self._figure.clear()
        self._canvas.draw_idle()
        self._results.clear()
        self._summary.setText("Ready to fit" if self._surface is not None else "No surface connected")
        self._update_script()

    def _output_file(self):
        if not self.output_path.strip():
            return None
        path = Path(self.output_path.strip()).expanduser().absolute()
        return path if path.suffix else path.with_suffix(".h5")

    def _update_script(self):
        enabled = self._surface is not None
        try:
            function, arguments = self._parameters()
        except ValueError as error:
            self._summary.setText(str(error))
            self._script.set_code(f"# {error}\n")
            enabled = False
        else:
            output = self._output_file()
            if output is not None and self._source_path is not None and output.resolve() == self._source_path.resolve():
                self._script.set_code("# Choose a different output path to preserve the upstream input.\n")
            else:
                self._script.set_code(fitting_script(
                    self._source_path, function, arguments, ("fit", "residual")[self.output_kind],
                    output, self.fill_nan,
                ))
        self._fit_button.setEnabled(enabled)
        self._save_button.setEnabled(enabled)

    @staticmethod
    def _draw_map(plot, surface, label):
        values = surface["z"] * 1e9
        vmin, vmax = _three_sigma_limits(values)
        plot.clear()
        OWDabam2DSurfaceFileReader._draw_map(
            plot, surface["x"] * 1e3, surface["y"] * 1e3, values, f"{label} [nm]",
            colormap=Colormap(name="temperature", vmin=vmin, vmax=vmax),
        )
        plot.setGraphXLabel("X [mm]")
        plot.setGraphYLabel("Y [mm]")

    def _current_fit(self):
        if self._surface is None:
            raise ValueError("Connect a surface first.")
        if self._fitted is None:
            function, arguments = self._parameters()
            fit, residual = fit_surfaces(self._surface, function, arguments)
            for plot, surface, label in zip(self._maps[1:], (fit, residual), ("Fit", "Residual")):
                self._draw_map(plot, surface, label)
            if function == "fit_polynomial":
                self._figure.clear()
                viz.plot_polynomial_coefficients(fit, ax=self._figure.subplots())
                self._canvas.draw_idle()
            self._show_results(fit, residual, function == "fit_polynomial")
            self._fitted = fit, residual
        return self._fitted

    def _show_results(self, fit, residual, polynomial):
        count, finite, rows = fit_statistics(self._surface, fit, residual)
        percentage = 100 * count / finite if finite else 0
        lines = [f"Fit coverage: {count:,} / {finite:,} finite input pixels ({percentage:.1f}%)", ""]
        if rows:
            lines.append(f"{'Figure [nm]':<14}{'PV':>14}{'PV (P99–P1)':>16}{'RMS':>18}")
            for label, (pv, robust_pv, rms) in zip(("Profile", "Fit", "Residual"), rows):
                lines.append(f"{label:<14}{pv:>14.6g}{robust_pv:>16.6g}{rms:>18.6g}")
        else:
            lines.append("No common finite samples.")
        if polynomial:
            meta = fit["meta"]
            circular = meta["basis"] == "zernike_circular"
            pair_label = "(n, m)" if circular else "(x, y) degree"
            pairs = meta["nm_pairs" if circular else "degree_pairs"]
            mode_label = "Noll" if circular else "Mode"
            lines += ["", f"{mode_label:>6}  {pair_label:<16}{'Coefficient [nm]':>20}"]
            for mode, pair, coefficient in zip(meta["modes"], pairs, meta["coefficients"]):
                lines.append(f"{mode:>6}  {str(pair):<16}{coefficient * 1e9:>20.6g}")
        self._results.setPlainText("\n".join(lines))
        self._summary.setText(f"{lines[0]}\n{format_height_statistics(self._surface['z'])}")

    def fit_surface(self):
        try:
            self._current_fit()
            self._tabs.setCurrentIndex(1)
        except (ValueError, TypeError, numpy.linalg.LinAlgError, RuntimeError) as error:
            self._summary.setText(str(error))

    def _select_output(self):
        start = self.output_path
        if not start.strip() and self._source_path is not None:
            suffix = ("fit", "residual")[self.output_kind]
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
            surface = self._current_fit()[self.output_kind]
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
