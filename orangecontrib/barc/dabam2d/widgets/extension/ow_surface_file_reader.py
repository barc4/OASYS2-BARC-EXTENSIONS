"""Load, preview, and save a single DABAM2D surface."""

from pathlib import Path

import numpy
from AnyQt.QtCore import Qt, QTimer
from AnyQt.QtWidgets import QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QLabel, QMessageBox, QScrollArea, QSplitter, QVBoxLayout
from matplotlib.figure import Figure
from orangewidget import gui
from orangewidget.settings import Setting
from orangewidget.widget import Output
from silx.gui.colors import Colormap
from silx.gui.plot import Plot2D

from dabam2d import io, processing
from oasys2.canvas.util.canvas_util import add_widget_parameters_to_module
from oasys2.widget import gui as oasysgui
from oasys2.widget.gui import FigureCanvas3D
from oasys2.widget.util.widget_objects import OasysSurfaceData, OasysThicknessErrorsData
from oasys2.widget.widget import OWWidget
from orangecontrib.shadow4.util.python_script import PythonScript

from ...utils.surface_recipe import Dabam2DSurfaceData, Operation, SurfaceRecipe
from ...utils.surface_statistics import format_height_statistics
from .._geometry import Dabam2DWindowGeometry


METROLOGY_FILES = (
    "Metrology Files (*.h5 *.hdf5 *.hdf *.dat *.datx *.xyz *.txt "
    "*.opd *.opdx *.OPD *.OPDX);;All Files (*)"
)


class _SurfaceMap(Plot2D):
    """Fit each new map after the tab has its visible plot dimensions."""

    def __init__(self):
        super().__init__()
        self._fit_pending = False
        self.setKeepDataAspectRatio(True)
        self.getMaskAction().setVisible(False)
        self.getRoiAction().setVisible(False)
        self.getColorBarWidget().setVisible(True)

    def fit_map(self):
        self._fit_pending = True
        if self.isVisible():
            QTimer.singleShot(0, self._fit_if_visible)

    def showEvent(self, event):
        super().showEvent(event)
        if self._fit_pending:
            QTimer.singleShot(0, self._fit_if_visible)

    def _fit_if_visible(self):
        if self._fit_pending and self.isVisible():
            self._fit_pending = False
            self.resetZoom()


class _SurfaceControls:
    """Shared sidebar controls and map presentation for surface widgets."""

    CONTROL_AREA_WIDTH = 370
    NUMBER_WIDTH = 90

    def _size_sidebar(self):
        self.controlArea.setMinimumWidth(self.CONTROL_AREA_WIDTH - 40)
        # Reserve space on the sidebar container too. Otherwise Qt can
        # clip the controls inside the scroll area when resizing the splitter.
        sidebar = self.controlArea
        while sidebar.parentWidget() is not None and sidebar.parentWidget() is not self:
            if isinstance(sidebar, QScrollArea) or isinstance(sidebar.parentWidget(), QSplitter):
                sidebar.setMinimumWidth(self.CONTROL_AREA_WIDTH)
                break
            sidebar = sidebar.parentWidget()

    def _add_scaling_controls(self, form, callback):
        for setting, label in (("height_scale", "Height scaling"), ("axes_scale", "Coordinate scaling")):
            field = oasysgui.widgetBox(None, orientation="horizontal")
            self._number(field, setting, None, float, callback)
            gui.rubber(field)
            form.addRow(label, field)

    def _add_adjustment_controls(self):
        adjustments = oasysgui.widgetBox(self.controlArea, "Basic Adjustments")
        fill_row = oasysgui.widgetBox(adjustments, orientation="horizontal")
        gui.checkBox(fill_row, self, "fill_nans", "Fill NaNs (radius in pixel)", callback=self._adjustments_changed)
        gui.rubber(fill_row)
        self._radius_edit = self._number(
            fill_row, "fill_radius", None, int, self._adjustments_changed,
        )
        for setting, label in (
            ("subtract_minimum", "Subtract minimum height"),
            ("transpose", "Transpose"),
            ("flip_x", "Flip X"),
            ("flip_y", "Flip Y"),
        ):
            gui.checkBox(adjustments, self, setting, label, callback=self._adjustments_changed)
        rotation_row = oasysgui.widgetBox(adjustments, orientation="horizontal")
        gui.checkBox(rotation_row, self, "rotate", "Rotation (degrees)", callback=self._adjustments_changed)
        gui.rubber(rotation_row)
        self._rotation_edit = self._number(
            rotation_row, "angle_deg", None, float, self._adjustments_changed,
        )

    def _preview_tab(self, label):
        tab = oasysgui.createTabPage(self._tabs, label)
        plot = _SurfaceMap()
        tab.layout().addWidget(plot)
        return tab, plot

    @staticmethod
    def _form(parent):
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        parent.layout().addLayout(form)
        return form

    def _number(self, parent, setting, label, value_type, callback):
        return oasysgui.lineEdit(
            parent, self, setting, label, valueType=value_type,
            orientation="horizontal", callback=callback, controlWidth=self.NUMBER_WIDTH,
        )

    def _path_field(self, setting, callback, browse):
        row = oasysgui.widgetBox(None, orientation="horizontal")
        oasysgui.lineEdit(row, self, setting, callback=callback)
        gui.button(row, self, "…", callback=browse, width=30, autoDefault=False)
        return row

    def _operations(self):
        """Return the enabled library calls in widget order."""
        if self.fill_nans:
            yield processing.fill_missing_heights, {"radius": self.fill_radius}
        if self.subtract_minimum:
            yield processing.subtract_minimum_height, {}
        if self.transpose:
            yield processing.transpose_surface, {}
        if self.flip_x:
            yield processing.flip_surface, {"axis": "x"}
        if self.flip_y:
            yield processing.flip_surface, {"axis": "y"}
        if self.rotate:
            yield processing.rotate_surface, {"angle_deg": self.angle_deg, "fill_value": 0.0}

    @staticmethod
    def _draw_map(plot, x, y, values, title, *, colormap=None):
        # A silx image has a constant pitch on each axis. Keep the native
        # scatter view for surfaces with nonuniform or singleton axes.
        if _regular_image_axis(x) and _regular_image_axis(y):
            dx = (x[-1] - x[0]) / (x.size - 1)
            dy = (y[-1] - y[0]) / (y.size - 1)
            plot.addImage(
                values, origin=(x[0] - dx / 2, y[0] - dy / 2), scale=(dx, dy),
                legend=title.split(" [", 1)[0], colormap=colormap,
            )
        else:
            xx, yy = numpy.meshgrid(x, y, copy=False)
            plot.addScatter(xx.ravel(), yy.ravel(), values.ravel(), legend=title.split(" [", 1)[0], colormap=colormap)
        plot.setGraphXLabel("X [m]")
        plot.setGraphYLabel("Y [m]")
        plot.setGraphTitle(title)
        plot.fit_map()

    def _draw_slopes(self, surface):
        try:
            surface = processing.surface_gradients(surface)
        except ValueError as error:
            for plot in (self._x_slope, self._y_slope):
                plot.setGraphTitle(str(error))
            return

        x_slope, y_slope = (surface[key] * 1e6 for key in ("dzdx", "dzdy"))
        vmin, vmax = _percentile_limits(x_slope, y_slope)
        for plot, values, title in (
            (self._x_slope, x_slope, "X slope [µrad]"),
            (self._y_slope, y_slope, "Y slope [µrad]"),
        ):
            colormap = Colormap(name="RdBu_r", vmin=vmin, vmax=vmax)
            self._draw_map(plot, surface["x"], surface["y"], values, title, colormap=colormap)

    def _show_error(self, error):
        QMessageBox.critical(self, "DABAM2D", str(error))
        if self.IS_DEVELOP:
            raise error


class OWDabam2DSurfaceFileReader(_SurfaceControls, Dabam2DWindowGeometry, OWWidget):
    name = "Surface File Reader"
    id = "barc_dabam2d_surface_file_reader"
    description = "Read and adjust a single metrology height map"
    icon = "icons/raw.png"
    priority = 1
    keywords = ["dabam2d", "metrology", "height", "surface"]

    class Outputs:
        surface_data = Output("Surface Data", OasysSurfaceData, default=True, auto_summary=False)
        thickness_errors_data = Output("Thickness Errors Data", OasysThicknessErrorsData, auto_summary=False)

    file_path = Setting("")
    height_scale = Setting(1.0)
    axes_scale = Setting(1.0)
    fill_nans = Setting(False)
    fill_radius = Setting(2)
    subtract_minimum = Setting(False)
    transpose = Setting(False)
    flip_x = Setting(False)
    flip_y = Setting(False)
    rotate = Setting(False)
    angle_deg = Setting(0.0)
    output_path = Setting("dabam2d_metrology.h5")

    def __init__(self):
        super().__init__()
        self._loaded_surface = None
        self._adjusted_surface = None
        self._slopes_ready = False

        self._size_sidebar()

        input_box = oasysgui.widgetBox(self.controlArea, "Input")
        input_form = self._form(input_box)
        input_form.addRow("File path", self._path_field("file_path", self._input_changed, self._select_input))
        self._add_scaling_controls(input_form, self._scaling_changed)
        gui.button(input_box, self, "Load", callback=self.load_surface, autoDefault=False)

        self._add_adjustment_controls()

        preview = oasysgui.widgetBox(self.controlArea, "Preview")
        self._render_button = gui.button(preview, self, "Preview Surface", callback=self.render_surface, autoDefault=False)

        output = oasysgui.widgetBox(self.controlArea, "Output")
        self._form(output).addRow(
            "File path", self._path_field("output_path", self._update_script, self._select_output)
        )
        self._save_button = gui.button(output, self, "Save and Send", callback=self.save_surface, autoDefault=False)

        self._summary = QLabel("No surface loaded", self.controlArea)
        self._summary.setWordWrap(True)
        self.controlArea.layout().addWidget(self._summary)
        gui.rubber(self.controlArea)

        self._tabs = oasysgui.tabWidget(self.mainArea)
        self._image_tab, self._image = self._preview_tab("Image")
        self._x_slope_tab, self._x_slope = self._preview_tab("X slope (dz/dx)")
        self._y_slope_tab, self._y_slope = self._preview_tab("Y slope (dz/dy)")

        script_tab = oasysgui.createTabPage(self._tabs, "Python Script")
        self._script = PythonScript()
        script_tab.layout().addWidget(self._script)
        self._tabs.currentChanged.connect(self._update_slope_previews)
        self._input_changed()

    def _select_input(self):
        path = oasysgui.selectFileFromDialog(
            self, self.file_path, "Select Metrology File",
            file_extension_filter=METROLOGY_FILES,
        )
        if path != self.file_path:
            self.file_path = path
            self._input_changed()

    def _input_changed(self):
        self._loaded_surface = None
        self._adjustments_changed()

    def _scaling_changed(self):
        if self._loaded_surface is None:
            self._update_script()
        else:
            self._load_surface()

    def _adjustments_changed(self):
        self._adjusted_surface = None
        self._slopes_ready = False
        self._radius_edit.setEnabled(self.fill_nans)
        self._rotation_edit.setEnabled(self.rotate)
        self._update_script()
        for plot in (self._image, self._x_slope, self._y_slope):
            plot.clear()
            plot.setGraphTitle("")
        if self._loaded_surface is None:
            self._summary.setText("No surface loaded")
            self._set_preview_actions(False)
            return

        try:
            surface = self._current_surface()
            height = surface["z"]
            vmin, vmax = _percentile_limits(height)
            self._draw_map(
                self._image, surface["x"], surface["y"], height, "Height [m]",
                colormap=Colormap(name="viridis", vmin=vmin, vmax=vmax),
            )
        except Exception as error:
            self._summary.setText("Preview unavailable")
            self._set_preview_actions(False)
            self._show_error(error)
        else:
            self._set_preview_actions(True)
            self._update_slope_previews()

    def _set_preview_actions(self, enabled):
        self._render_button.setEnabled(enabled)
        self._save_button.setEnabled(enabled)

    def _update_script(self):
        if not self.file_path.strip():
            self._script.set_code("# Select a metrology file to generate the script.\n")
            return

        output = str(self._output_file().absolute()) if self.output_path.strip() else None
        self._script.set_code(self._recipe(output).python_script())

    def _recipe(self, output_path):
        return SurfaceRecipe(
            source_path=str(Path(self.file_path).expanduser().absolute()),
            axes_scale=self.axes_scale,
            height_scale=self.height_scale,
            operations=tuple(
                Operation(operation.__name__, tuple(arguments.items()))
                for operation, arguments in self._operations()
            ),
            output_path=output_path,
        )

    def load_surface(self):
        self._tabs.setCurrentWidget(self._image_tab)
        self._load_surface()

    def _load_surface(self):
        self._input_changed()
        try:
            if not self.file_path.strip():
                raise ValueError("Select a metrology file first.")
            self._loaded_surface = io.read_height_profile(
                Path(self.file_path).expanduser(),
                axes_scale=self.axes_scale,
                height_scale=self.height_scale,
            )
        except Exception as error:
            self._show_error(error)
        else:
            self._adjustments_changed()

    def _current_surface(self):
        if self._loaded_surface is None:
            raise ValueError("Load a surface first.")
        if self._adjusted_surface is None:
            surface = self._loaded_surface
            for operation, arguments in self._operations():
                surface = operation(surface, **arguments)
            self._adjusted_surface = surface

            z = surface["z"]
            ny, nx = z.shape
            self._summary.setText(
                f"{nx} × {ny} samples · {numpy.isnan(z).sum()} NaNs\n{format_height_statistics(z)}"
            )
        return self._adjusted_surface

    def render_surface(self):
        try:
            surface = self._current_surface()
            x, y, z = (surface[key] for key in ("x", "y", "z"))
            dialog = QDialog(self)
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.setWindowTitle("Surface Preview")
            dialog.resize(740, 580)
            layout = QVBoxLayout(dialog)
            figure = Figure(figsize=(7, 5), layout="constrained")
            axis = figure.add_subplot(projection="3d")
            canvas = FigureCanvas3D(fig=figure, ax=axis, show_legend=False, show_buttons=False)
            xx, yy = numpy.meshgrid(x, y, copy=False)
            vmin, vmax = _percentile_limits(z)
            colors = {"cmap": "viridis", "vmin": vmin, "vmax": vmax}
            if min(z.shape) > 1:
                axis.plot_surface(xx, yy, z, **colors)
            else:
                axis.scatter(xx.ravel(), yy.ravel(), z.ravel(), c=z.ravel(), **colors)
            axis.set(xlabel="X [m]", ylabel="Y [m]", zlabel="Height [m]")
            layout.addWidget(canvas)
            buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=dialog)
            buttons.rejected.connect(dialog.close)
            layout.addWidget(buttons)
            dialog.show()
        except Exception as error:
            self._show_error(error)

    def _update_slope_previews(self):
        if (self._slopes_ready or self._adjusted_surface is None
                or self._tabs.currentWidget() not in (self._x_slope_tab, self._y_slope_tab)):
            return
        self._draw_slopes(self._adjusted_surface)
        self._slopes_ready = True

    def _select_output(self):
        start = self.output_path
        if not start.strip() and self.file_path.strip():
            source = Path(self.file_path).expanduser()
            start = str(source.with_name(f"{source.stem}_dabam2d.h5"))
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
            surface = self._current_surface()
            if not self.output_path.strip():
                self._select_output()
                if not self.output_path.strip():
                    return

            destination = self._output_file().absolute()
            self.output_path = str(destination)
            self._update_script()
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
            self.Outputs.surface_data.send(
                Dabam2DSurfaceData(
                    xx=surface["x"], yy=surface["y"], zz=surface["z"], surface_data_file=path,
                    recipe=self._recipe(path),
                )
            )
            self.Outputs.thickness_errors_data.send(
                OasysThicknessErrorsData(thickness_error_profile_data_files=[path])
            )
            self.setStatusMessage("Saved and sent")
        except Exception as error:
            self._show_error(error)

    def _output_file(self):
        path = Path(self.output_path).expanduser()
        return path if path.suffix else path.with_suffix(".h5")



def _percentile_limits(*maps):
    samples = numpy.concatenate([values[numpy.isfinite(values)] for values in maps])
    if not samples.size:
        return None, None
    lower, upper = numpy.percentile(samples, (1, 99))
    return lower, upper


def _regular_image_axis(axis):
    return axis.size > 1 and numpy.allclose(
        numpy.diff(axis), (axis[-1] - axis[0]) / (axis.size - 1), rtol=1e-4, atol=0,
    )


add_widget_parameters_to_module(__name__)
