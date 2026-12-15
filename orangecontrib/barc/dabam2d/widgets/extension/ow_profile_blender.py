"""Sum height maps from files and connected DABAM2D widgets."""

from itertools import groupby
from pathlib import Path

from AnyQt.QtWidgets import QFileDialog, QLabel, QListWidget, QMessageBox
from orangewidget import gui
from orangewidget.settings import Setting
from orangewidget.widget import Input, MultiInput, Output
from silx.gui.colors import Colormap

from dabam2d import io
from dabam2d.profiles import sum_profiles
from oasys2.canvas.util.canvas_util import add_widget_parameters_to_module
from oasys2.widget import gui as oasysgui
from oasys2.widget.util.widget_objects import OasysSurfaceData, OasysThicknessErrorsData
from oasys2.widget.widget import OWWidget
from orangecontrib.shadow4.util.python_script import PythonScript

from ...utils.surface_fitting import read_saved_surface
from ...utils.surface_recipe import Dabam2DSurfaceData, SurfaceRecipe, profile_load_loop
from ...utils.surface_statistics import format_height_statistics
from .._geometry import Dabam2DWindowGeometry
from .ow_surface_file_reader import _SurfaceControls, _regular_image_axis, _percentile_limits


HDF5_FILES = "HDF5 Files (*.h5 *.hdf5 *.hdf)"


class OWDabam2DProfileBlender(_SurfaceControls, Dabam2DWindowGeometry, OWWidget):
    name = "Profile Blender"
    id = "barc_dabam2d_profile_blender"
    description = "Sum registered metrology height maps on a common grid"
    icon = "icons/blender.png"
    priority = 1.2
    keywords = ["dabam2d", "blend", "sum", "metrology", "surface"]

    class Inputs:
        surface_data = MultiInput("Surface Data", OasysSurfaceData, default=True, auto_summary=False)
        surface_batch = Input("Surface Batch", list, auto_summary=False)

    class Outputs:
        surface_data = Output("Surface Data", OasysSurfaceData, default=True, auto_summary=False)
        thickness_errors_data = Output("Thickness Errors Data", OasysThicknessErrorsData, auto_summary=False)

    file_paths = Setting([])
    range_mode = Setting(0)
    output_path = Setting("dabam2d_metrology_sum.h5")

    def __init__(self):
        super().__init__()
        self._batch = []
        self._surfaces = []
        self._size_sidebar()

        input_box = oasysgui.widgetBox(self.controlArea, "Input")
        self._sources = QListWidget(input_box)
        self._sources.setMaximumHeight(150)
        self._sources.currentRowChanged.connect(self._source_selected)
        input_box.layout().addWidget(self._sources)
        buttons = oasysgui.widgetBox(input_box, orientation="horizontal")
        gui.button(buttons, self, "Add Files…", callback=self._select_files, autoDefault=False)
        self._remove = gui.button(buttons, self, "Remove File", callback=self._remove_file, autoDefault=False)

        preview = oasysgui.widgetBox(self.controlArea, "Preview")
        gui.comboBox(
            preview, self, "range_mode", label="Range", orientation="horizontal",
            items=["Intersection", "Union"], callback=self._invalidate,
        )
        self._preview = gui.button(preview, self, "Preview Blend", callback=self.preview_blend, autoDefault=False)

        output = oasysgui.widgetBox(self.controlArea, "Output")
        self._form(output).addRow("File path", self._path_field("output_path", self._output_changed, self._select_output))
        self._save = gui.button(output, self, "Save and Send", callback=self.save_surface, autoDefault=False)
        self._summary = QLabel(self.controlArea)
        self._summary.setWordWrap(True)
        self.controlArea.layout().addWidget(self._summary)
        gui.rubber(self.controlArea)

        self._tabs = oasysgui.tabWidget(self.mainArea)
        _, self._image = self._preview_tab("Image")
        self._x_slope_tab, self._x_slope = self._preview_tab("X slope (dz/dx)")
        self._y_slope_tab, self._y_slope = self._preview_tab("Y slope (dz/dy)")
        self._script_tab = oasysgui.createTabPage(self._tabs, "Python Script")
        self._script = PythonScript()
        self._script_tab.layout().addWidget(self._script)
        self._tabs.currentChanged.connect(self._update_current_tab)
        self._refresh_sources()

    @Inputs.surface_data
    def set_surface(self, index, surface):
        self._surfaces[index] = surface

    @Inputs.surface_data.insert
    def insert_surface(self, index, surface):
        self._surfaces.insert(index, surface)

    @Inputs.surface_data.remove
    def remove_surface(self, index):
        del self._surfaces[index]

    @Inputs.surface_batch
    def set_batch(self, batch):
        self._batch = batch or []

    def handleNewSignals(self):
        self._refresh_sources()

    def _select_files(self):
        start = str(Path(self.file_paths[-1]).parent) if self.file_paths else ""
        paths, _ = QFileDialog.getOpenFileNames(self, "Select DABAM2D Files", start, HDF5_FILES)
        files = list(dict.fromkeys([*self.file_paths, *paths]))
        if files != self.file_paths:
            first_new = len(self.file_paths)
            self.file_paths = files
            self._refresh_sources(first_new)

    def _source_selected(self, row):
        self._remove.setEnabled(0 <= row < len(self.file_paths))

    def _remove_file(self):
        row = self._sources.currentRow()
        if 0 <= row < len(self.file_paths):
            self.file_paths = self.file_paths[:row] + self.file_paths[row + 1:]
            self._refresh_sources(row)

    def _refresh_sources(self, row=0):
        self._sources.clear()
        for path in self.file_paths:
            self._add_source(Path(path).name, path)
        for kind, surfaces in (("Batch", self._batch), ("Connected", self._surfaces)):
            for index, surface in enumerate(surfaces, 1):
                if surface is None:
                    continue
                recipe = getattr(surface, "recipe", None)
                path = getattr(surface, "surface_data_file", None) or getattr(recipe, "source_path", None)
                label = Path(path).name if path else f"Surface {index}"
                self._add_source(f"{label} ({kind})", path)
        count = self._sources.count()
        self._sources.setCurrentRow(min(row, count - 1))
        self._source_selected(self._sources.currentRow())
        self._preview.setEnabled(bool(count))
        self._save.setEnabled(bool(count))
        self._invalidate()

    def _add_source(self, label, path):
        self._sources.addItem(label)
        if path:
            self._sources.item(self._sources.count() - 1).setToolTip(str(path))

    def _invalidate(self):
        self._preview_surface = None
        self._slopes_ready = False
        self._script_dirty = True
        for plot in (self._image, self._x_slope, self._y_slope):
            plot.clear()
            plot.setGraphTitle("")
        self._update_current_tab()
        count = self._sources.count()
        self._summary.setText(f"{count} surfaces ready to blend" if count else "No surfaces selected")
        self.setStatusMessage("")

    def _connected_surfaces(self):
        return (surface for surface in (*self._batch, *self._surfaces) if surface is not None)

    def _domain(self):
        return ("intersection", "union")[self.range_mode]

    def _update_current_tab(self):
        tab = self._tabs.currentWidget()
        if tab is self._script_tab and self._script_dirty:
            self._update_script()
            self._script_dirty = False
        if (tab in (self._x_slope_tab, self._y_slope_tab)
                and self._preview_surface is not None and not self._slopes_ready):
            self._draw_slopes(self._preview_surface)
            self._slopes_ready = True

    @staticmethod
    def _replay_settings(surface):
        recipe = getattr(surface, "recipe", None)
        if not surface.surface_data_file and recipe and recipe.source_path and not recipe.legacy:
            return recipe.axes_scale, recipe.height_scale, recipe.operations
        return None

    def _output_changed(self):
        self._script_dirty = True
        self._update_current_tab()

    def _update_script(self):
        files = [str(Path(path).expanduser().absolute()) for path in self.file_paths]
        connected = list(self._connected_surfaces())
        if not (files or connected):
            self._script.set_code("# Add files or connect surfaces to generate the blend script.\n")
            return

        if (any(surface is not None and not surface.surface_data_file for surface in self._surfaces)
                or any(not surface.surface_data_file and self._replay_settings(surface) is None
                       for surface in self._batch if surface is not None)):
            self._script.set_code("# Use Save and Send on each connected surface to generate the blend script.\n")
            return

        imports = ["from dabam2d import viz", "from dabam2d.profiles import sum_profiles"]
        lines = []
        if files:
            lines.append("profiles = []")
            imports.insert(0, "import h5py")
            lines.extend(("", "paths = [", *(f"    {path!r}," for path in files), "]"))
            lines.extend((
                "for path in paths:",
                "    with h5py.File(path, 'r') as file:",
                "        group = file['surface_file']",
                "        profiles.append({key.lower(): group[key][()] for key in ('X', 'Y', 'Z')})",
            ))

        for settings, surfaces in groupby(connected, key=self._replay_settings):
            if settings is not None:
                if "from dabam2d import io, processing, viz" not in imports:
                    imports[imports.index("from dabam2d import viz")] = "from dabam2d import io, processing, viz"
                if lines:
                    lines.append("")
                paths = [surface.recipe.source_path for surface in surfaces]
                lines.extend(profile_load_loop(paths, *settings, initialize=not lines))
                continue

            if not lines:
                lines.append("profiles = []")
            for surface in surfaces:
                path = str(Path(surface.surface_data_file).expanduser().absolute())
                if "import h5py" not in imports:
                    imports.insert(0, "import h5py")
                lines.extend((
                    "",
                    f"with h5py.File({path!r}, 'r') as file:",
                    "    group = file['surface_file']",
                    "    profiles.append({key.lower(): group[key][()] for key in ('X', 'Y', 'Z')})",
                ))

        lines.extend(("", f"blend = sum_profiles(profiles, domain={self._domain()!r})"))
        if self.output_path.strip():
            if "from dabam2d import viz" in imports:
                imports[imports.index("from dabam2d import viz")] = "from dabam2d import io, viz"
            lines.extend(("", f"io.write_height_profile({str(self._output_file())!r}, blend, overwrite=True)"))
        lines.extend(("", "viz.plot_height_profile(blend, aspect_ratio=False)", "viz.show()", ""))
        self._script.set_code("\n".join([*imports, "", *lines]))

    def _blend(self):
        profiles = []
        for path in self.file_paths:
            try:
                profiles.append(read_saved_surface(Path(path).expanduser()))
            except (OSError, KeyError) as error:
                raise ValueError(f"{path}: {error}") from error
        profiles.extend(
            {"x": surface.xx, "y": surface.yy, "z": surface.zz}
            for surface in self._connected_surfaces()
        )
        return sum_profiles(profiles, domain=self._domain())

    def _show_blend(self, surface):
        x, y, z = (surface[key] for key in ("x", "y", "z"))
        vmin, vmax = _percentile_limits(z)
        self._preview_surface = surface
        self._slopes_ready = False
        for plot in (self._image, self._x_slope, self._y_slope):
            plot.clear()
            plot.setGraphTitle("")
        self._draw_map(
            self._image, x, y, z, "Height [m]",
            colormap=Colormap(name="viridis", vmin=vmin, vmax=vmax),
        )
        pitches = [
            f"Δ{label} = {(axis[-1] - axis[0]) / (axis.size - 1):.6g} m"
            if _regular_image_axis(axis) else f"Δ{label}: {'single sample' if axis.size == 1 else 'nonuniform'}"
            for label, axis in (("x", x), ("y", y))
        ]
        self._summary.setText(
            f"{x.size} × {y.size} samples\n{' · '.join(pitches)}\n{format_height_statistics(z)}"
        )

        self._update_current_tab()

    def preview_blend(self):
        try:
            self._show_blend(self._blend())
        except (OSError, TypeError, ValueError) as error:
            self._show_error(error)

    def _select_output(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save as DABAM2D", self.output_path, HDF5_FILES,
            options=QFileDialog.DontConfirmOverwrite,
        )
        if path:
            self.output_path = path
            self._output_changed()

    def _output_file(self):
        path = Path(self.output_path).expanduser().absolute()
        return path if path.suffix else path.with_suffix(".h5")

    def save_surface(self):
        try:
            surface = self._blend()
            self._show_blend(surface)
            if not self.output_path.strip():
                self._select_output()
                if not self.output_path.strip():
                    return

            destination = self._output_file()
            self.output_path = str(destination)
            self._output_changed()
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
        except (OSError, TypeError, ValueError) as error:
            self._show_error(error)


add_widget_parameters_to_module(__name__)
