"""Common controls, preview and export for synthetic DABAM2D maps."""

from pathlib import Path

import numpy as np
from AnyQt.QtWidgets import QFileDialog, QLabel, QMessageBox
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from orangewidget import gui
from orangewidget.settings import Setting
from orangewidget.widget import Output
from silx.gui.colors import Colormap

from dabam2d import io
from oasys2.widget import gui as oasysgui
from oasys2.widget.gui import Styles
from oasys2.widget.util.widget_objects import OasysSurfaceData, OasysThicknessErrorsData
from oasys2.widget.widget import OWWidget
from orangecontrib.shadow4.util.python_script import PythonScript

from ...utils.surface_recipe import Dabam2DSurfaceData, SurfaceRecipe
from ...utils.surface_statistics import format_height_statistics
from .._geometry import Dabam2DWindowGeometry
from .ow_surface_file_reader import _SurfaceControls, _percentile_limits


class SurfaceGenerator(_SurfaceControls, Dabam2DWindowGeometry, OWWidget, openclass=True):
    class Outputs:
        surface_data = Output("Surface Data", OasysSurfaceData, default=True, auto_summary=False)
        thickness_errors_data = Output("Thickness Errors Data", OasysThicknessErrorsData, auto_summary=False)

    size_x_mm = Setting(10.0)
    size_y_mm = Setting(10.0)
    pixel_um = Setting(10.0)
    seed = Setting(42)

    def __init__(self):
        super().__init__()
        self._surface = None
        self._size_sidebar()
        row = oasysgui.widgetBox(self.controlArea, "", addSpace=False, orientation="horizontal", width=390)
        self._generate_button = gui.button(row, self, "Generate", callback=self.generate)
        self._generate_button.setStyleSheet(Styles.button_blue)

        grid = oasysgui.widgetBox(self.controlArea, "Surface Grid")
        self._number(grid, "size_x_mm", "Horizontal size [mm]", float, self._changed)
        self._number(grid, "size_y_mm", "Vertical size [mm]", float, self._changed)
        self._number(grid, "pixel_um", "Pixel size [µm]", float, self._changed)
        self._grid_label = QLabel()
        grid.layout().addWidget(self._grid_label)
        self._add_parameters(oasysgui.widgetBox(self.controlArea, self.name))

        preview = oasysgui.widgetBox(self.controlArea, "Preview")
        self._preview_button = gui.button(preview, self, "Preview Surface", callback=self.render_surface,
                                          autoDefault=False)
        self._summary = QLabel()
        self._summary.setWordWrap(True)
        preview.layout().addWidget(self._summary)
        output = oasysgui.widgetBox(self.controlArea, "Output")
        self._form(output).addRow("File path", self._path_field("output_path", self._update_script, self._select_output))
        self._save_button = gui.button(output, self, "Save and Send", callback=self.save_surface, autoDefault=False)
        gui.rubber(self.controlArea)

        self._tabs = oasysgui.tabWidget(self.mainArea)
        _, self._image = self._preview_tab("Image")
        _, self._x_slope = self._preview_tab("X Slope")
        _, self._y_slope = self._preview_tab("Y Slope")
        detail = oasysgui.createTabPage(self._tabs, self.detail_title)
        self._figure = Figure(layout="constrained")
        self._canvas = FigureCanvasQTAgg(self._figure)
        detail.layout().addWidget(self._canvas)
        script = oasysgui.createTabPage(self._tabs, "Python Script")
        self._script = PythonScript()
        script.layout().addWidget(self._script)
        self._changed()

    def _grid(self):
        sx, sy, pitch = self.size_x_mm / 1000, self.size_y_mm / 1000, self.pixel_um / 1e6
        if not np.isfinite([sx, sy, pitch]).all() or pitch <= 0 or min(sx, sy) < pitch:
            raise ValueError("Use a positive pixel size and at least one pixel interval per axis.")
        return sx, sy, pitch, round(sx / pitch) + 1, round(sy / pitch) + 1

    def _changed(self):
        try:
            *_, nx, ny = self._grid()
            self._grid_label.setText(f"Grid (X × Y)    {nx} × {ny} pixels")
        except (ValueError, OverflowError):
            self._grid_label.setText("Invalid grid")
        self.setStatusMessage("")
        self._surface = None
        self._save_button.setEnabled(False)
        self._preview_button.setEnabled(False)
        self._summary.setText("Click Generate to preview the surface.")
        for plot in (self._image, self._x_slope, self._y_slope):
            plot.clear()
            plot.setGraphTitle("")
        self._figure.clear()
        self._canvas.draw_idle()
        self._update_script()

    def generate(self):
        self._changed()
        try:
            surface, lines = self._generate(*self._grid())
            z = surface["z"]
            vmin, vmax = _percentile_limits(z)
            self._draw_map(self._image, surface["x"], surface["y"], z, "Height [m]",
                           colormap=Colormap(name="viridis", vmin=vmin, vmax=vmax))
            self._draw_slopes(surface)
            self._draw_detail(surface)
            self._canvas.draw_idle()
            self._summary.setText(format_height_statistics(z))
            self._surface = surface
            self._lines = lines
            self._update_script()
            self._save_button.setEnabled(True)
            self._preview_button.setEnabled(True)
        except Exception as error:
            self._changed()
            self._show_error(error)

    def _current_surface(self):
        if self._surface is None:
            raise ValueError("Generate a surface first.")
        return self._surface

    def _output_file(self):
        if self.output_path.strip():
            path = Path(self.output_path.strip()).expanduser().absolute()
            return path if path.suffix else path.with_suffix(".h5")

    def _update_script(self):
        if self._surface is None:
            self._script.set_code("# Click Generate to create a reproducible script.")
            return
        lines = list(self._lines)
        path = self._output_file()
        if path:
            lines.extend(["", f"io.write_height_profile({str(path)!r}, surface, overwrite=True)"])
        lines.extend(["", "viz.plot_height_profile(surface, aspect_ratio=False)", self.detail_script, "viz.show()"])
        self._script.set_code("\n".join(lines) + "\n")

    def _select_output(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save as DABAM2D", self.output_path, "HDF5 Files (*.h5 *.hdf5)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if path:
            self.output_path = path
            self.output_path = str(self._output_file())
            self._update_script()

    def save_surface(self):
        try:
            surface = self._current_surface()
            if self._output_file() is None:
                self._select_output()
            destination = self._output_file()
            if destination is None:
                return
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
                meta=surface["meta"], recipe=SurfaceRecipe(source_path=path, legacy=True),
            ))
            self.Outputs.thickness_errors_data.send(
                OasysThicknessErrorsData(thickness_error_profile_data_files=[path]),
            )
            self.setStatusMessage("Saved and sent")
            self._update_script()
        except Exception as error:
            self._show_error(error)
