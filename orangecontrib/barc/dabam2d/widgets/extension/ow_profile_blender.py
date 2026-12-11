"""Sum height maps from files and connected DABAM2D widgets."""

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
from oasys2.widget.util.widget_objects import OasysSurfaceData
from oasys2.widget.widget import OWWidget

from ...utils.surface_fitting import read_saved_surface
from ...utils.surface_statistics import format_height_statistics
from .._geometry import Dabam2DWindowGeometry
from .ow_surface_file_reader import _SurfaceControls, _regular_image_axis, _three_sigma_limits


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

    file_paths = Setting([])
    range_mode = Setting(0)
    output_path = Setting("")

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
            items=["Common overlap", "Full extent"], callback=self._invalidate,
        )
        self._preview = gui.button(preview, self, "Preview Blend", callback=self.preview_blend, autoDefault=False)

        output = oasysgui.widgetBox(self.controlArea, "Output")
        self._form(output).addRow("File path", self._path_field("output_path", None, self._select_output))
        self._save = gui.button(output, self, "Save and Send", callback=self.save_surface, autoDefault=False)
        self._summary = QLabel(self.controlArea)
        self._summary.setWordWrap(True)
        self.controlArea.layout().addWidget(self._summary)
        gui.rubber(self.controlArea)

        self._tabs = oasysgui.tabWidget(self.mainArea)
        _, self._image = self._preview_tab("Image")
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
        self._image.clear()
        self._image.setGraphTitle("")
        count = self._sources.count()
        self._summary.setText(f"{count} surfaces ready to blend" if count else "No surfaces selected")
        self.setStatusMessage("")

    def _blend(self):
        profiles = []
        for path in self.file_paths:
            try:
                profiles.append(read_saved_surface(Path(path).expanduser()))
            except (OSError, KeyError) as error:
                raise ValueError(f"{path}: {error}") from error
        profiles.extend(
            {"x": surface.xx, "y": surface.yy, "z": surface.zz}
            for surface in (*self._batch, *self._surfaces) if surface is not None
        )
        domain = ("intersection", "union")[self.range_mode]
        return sum_profiles(profiles, domain=domain)

    def _show_blend(self, surface):
        x, y, z = (surface[key] for key in ("x", "y", "z"))
        vmin, vmax = _three_sigma_limits(z)
        self._image.clear()
        self._draw_map(
            self._image, x, y, z, "Height [m]",
            colormap=Colormap(name="temperature", vmin=vmin, vmax=vmax),
        )
        pitches = [
            f"Δ{label} = {(axis[-1] - axis[0]) / (axis.size - 1):.6g} m"
            if _regular_image_axis(axis) else f"Δ{label}: {'single sample' if axis.size == 1 else 'nonuniform'}"
            for label, axis in (("x", x), ("y", y))
        ]
        self._summary.setText(
            f"{x.size} × {y.size} samples\n{' · '.join(pitches)}\n{format_height_statistics(z)}"
        )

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

    def save_surface(self):
        try:
            surface = self._blend()
            self._show_blend(surface)
            if not self.output_path.strip():
                self._select_output()
                if not self.output_path.strip():
                    return

            destination = Path(self.output_path).expanduser().absolute()
            if not destination.suffix:
                destination = destination.with_suffix(".h5")
            self.output_path = str(destination)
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

            self.Outputs.surface_data.send(OasysSurfaceData(
                xx=surface["x"], yy=surface["y"], zz=surface["z"], surface_data_file=str(destination),
            ))
            self.setStatusMessage("Saved and sent")
        except (OSError, TypeError, ValueError) as error:
            self._show_error(error)


add_widget_parameters_to_module(__name__)
