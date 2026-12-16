"""Browse an official or local DABAM2D catalog and export a single profile."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from AnyQt.QtCore import Qt
from AnyQt.QtGui import QFontDatabase, QFontMetrics
from AnyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QGridLayout, QLabel,
    QLineEdit, QMessageBox, QRadioButton, QTableWidget, QTableWidgetItem, QPlainTextEdit,
)
from orangewidget import gui
from orangewidget.settings import Setting
from orangewidget.utils.concurrent import FutureWatcher
from orangewidget.widget import Output
from silx.gui.colors import Colormap

from dabam2d import io, metadata
from dabam2d.catalog import filter_catalog, load_catalog, load_profile
from oasys2.canvas.util.canvas_util import add_widget_parameters_to_module
from oasys2.widget import gui as oasysgui
from oasys2.widget.util.widget_objects import OasysSurfaceData, OasysThicknessErrorsData
from oasys2.widget.widget import OWWidget
from orangecontrib.shadow4.util.python_script import PythonScript

from ...utils.catalog_browser import catalog_script, metadata_text, validate_entries
from ...utils.surface_recipe import Dabam2DSurfaceData, SurfaceRecipe
from ...utils.surface_statistics import format_height_statistics
from .._geometry import Dabam2DWindowGeometry
from .ow_surface_file_reader import _SurfaceControls, _percentile_limits


OFFICIAL_CATALOG = (
    "https://huggingface.co/datasets/oasys-esrf-kit/dabam2d/resolve/main/catalog/"
    "dabam2d-summary.json"
)


def _build_date_label(catalog):
    statistics = catalog.get("statistics")
    stamp = statistics.get("build_date") if isinstance(statistics, dict) else None
    unavailable = "Database build date unavailable"
    if not isinstance(stamp, str):
        return unavailable
    try:
        built = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return unavailable
    if built.tzinfo is None:
        return f"Database built {built:%Y-%m-%d}"
    return f"Database built {built.astimezone(timezone.utc):%Y-%m-%d %H:%M:%S} UTC"


class OWDabam2DCatalogBrowser(_SurfaceControls, Dabam2DWindowGeometry, OWWidget):
    name = "Catalog Browser"
    id = "barc_dabam2d_catalog_browser"
    description = "Search DABAM2D and retrieve a published metrology profile"
    icon = "icons/server-storage.png"
    priority = 0.9
    keywords = ["dabam2d", "catalog", "database", "metrology"]

    class Outputs:
        surface_data = Output("Surface Data", OasysSurfaceData, default=True, auto_summary=False)
        thickness_errors_data = Output("Thickness Errors Data", OasysThicknessErrorsData, auto_summary=False)

    local = Setting(False)
    catalog_path = Setting("")
    output_path = Setting("")
    fill_nan = Setting(False)
    automatic_name = Setting(True)

    def __init__(self):
        super().__init__()
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._watcher = None
        self._profile = self._entry = self._catalog = self._source = None
        self._filters = {}
        self._size_sidebar()
        self._database = oasysgui.widgetBox(self.controlArea, "Database")
        modes = oasysgui.widgetBox(self._database, orientation="horizontal")
        self._official = QRadioButton("Official DABAM2D")
        self._local = QRadioButton("Local catalog")
        for button in (self._official, self._local):
            modes.layout().addWidget(button)
        self._local.setChecked(self.local)
        self._official.setChecked(not self.local)
        self._local.toggled.connect(self._change_mode)
        self._local_field = self._path_field("catalog_path", self._source_changed, self._browse)
        self._database.layout().addWidget(self._local_field)
        self._database_button = gui.button(self._database, self, "Retrieve Database",
                                           callback=self.retrieve_database, autoDefault=False)
        self._build_filters()
        self._retrieve = gui.button(self.controlArea, self, "Retrieve Profile",
                                    callback=self.retrieve_profile, autoDefault=False)
        output = oasysgui.widgetBox(self.controlArea, "Output")
        self._form(output).addRow("File path", self._path_field("output_path", self._edited, self._choose_output))
        gui.checkBox(output, self, "fill_nan", "Replace NaNs with zero on export", callback=self._update_script)
        self._save = gui.button(output, self, "Save and Send", callback=self.save_surface, autoDefault=False)
        self._build_date = QLabel()
        self._build_date.setWordWrap(True)
        self.controlArea.layout().addWidget(self._build_date)
        gui.rubber(self.controlArea)

        self._tabs = oasysgui.tabWidget(self.mainArea)
        catalog_tab = oasysgui.createTabPage(self._tabs, "Catalog")
        self._table = QTableWidget(0, 10)
        self._table.setHorizontalHeaderLabels([
            "ID", "Optic", "Shape", "Substrate", "RM [m]", "RS [m]",
            "Width [mm]", "Length [mm]", "RMS [nm]", "Facility",
        ])
        self._table.setSelectionMode(QAbstractItemView.SingleSelection)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setSortIndicator(0, Qt.AscendingOrder)
        self._table.itemSelectionChanged.connect(self._select_entry)
        catalog_tab.layout().addWidget(self._table)
        self._count = QLabel()
        catalog_tab.layout().addWidget(self._count)
        self._metadata = QPlainTextEdit()
        self._metadata.setReadOnly(True)
        self._metadata.setLineWrapMode(QPlainTextEdit.NoWrap)
        results_font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        metrics = QFontMetrics(results_font)
        if metrics.horizontalAdvance("i") != metrics.horizontalAdvance("W"):
            results_font.setFamilies(["Menlo", "DejaVu Sans Mono", "Consolas", "Courier New"])
        self._metadata.setFont(results_font)
        oasysgui.createTabPage(self._tabs, "Metadata").layout().addWidget(self._metadata)
        self._image_tab, self._image = self._preview_tab("Image")
        self._x_slope_tab, self._x_slope = self._preview_tab("X slope (dz/dx)")
        self._y_slope_tab, self._y_slope = self._preview_tab("Y slope (dz/dy)")
        self._script = PythonScript()
        oasysgui.createTabPage(self._tabs, "Python Script").layout().addWidget(self._script)
        self._summary = QLabel()
        self._summary.setTextFormat(Qt.PlainText)
        self.mainArea.layout().addWidget(self._summary)
        self._source_changed()

    def _build_filters(self):
        self._filter_box = oasysgui.widgetBox(self.controlArea, "Filters")
        grid = QGridLayout()
        grid.setVerticalSpacing(3)
        self._filter_box.layout().addLayout(grid)
        self._fields = {}
        for row, (key, label, options) in enumerate((
            ("optic", "Optic", metadata.OPTICS),
            ("surface_shape", "Surface shape", metadata.SURFACE_SHAPES),
            ("substrate", "Substrate", ("Al", "Be", "C*", "Si", "Ge", "SiC", "SU-8")),
        )):
            check = QCheckBox(label)
            menu = QComboBox()
            menu.addItems(options)
            menu.setEnabled(False)
            check.toggled.connect(menu.setEnabled)
            grid.addWidget(check, row, 0)
            grid.addWidget(menu, row, 1, 1, 2)
            self._fields[key] = (check, menu)
        for column, title in enumerate(("Min [m]", "Max [m]"), 1):
            grid.addWidget(QLabel(title), 3, column)
        for row, (key, label) in enumerate((("rm", "RM"), ("rs", "RS"), ("width", "Width"),
                                            ("length", "Length"), ("height_rms", "Height RMS")), 4):
            check = QCheckBox(label)
            grid.addWidget(check, row, 0)
            bounds = (QLineEdit(), QLineEdit())
            for column, field in enumerate(bounds, 1):
                field.setEnabled(False)
                field.setToolTip("Metres, e.g. 1e-6. Leave one end blank for an open range.")
                check.toggled.connect(field.setEnabled)
                grid.addWidget(field, row, column)
            self._fields[key] = (check, *bounds)
        actions = oasysgui.widgetBox(self._filter_box, orientation="horizontal")
        gui.button(actions, self, "Reset Filters", callback=self.reset_filters, autoDefault=False)
        gui.button(actions, self, "Apply Filters", callback=self.apply_filters, autoDefault=False)

    def _change_mode(self, local):
        self.local = local
        self._source_changed()

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open Local Catalog", self.catalog_path, "Catalog (*.json)")
        if path:
            self.catalog_path = path
            self._source_changed()

    def _source_changed(self):
        self._local_field.setEnabled(self.local)
        self._source = self._catalog = None
        self._build_date.clear()
        self._filter_box.setEnabled(False)
        self._show_entries([])
        self._count.setText("Retrieve a database to browse profiles.")

    def retrieve_database(self):
        self._source_changed()
        source = OFFICIAL_CATALOG
        if self.local:
            source = Path(self.catalog_path.strip()).expanduser().absolute()
            if source.suffix.lower() != ".json" or not source.is_file():
                self._show_error(ValueError("Select an existing local JSON file."))
                return
        self._source = source
        self._start(load_catalog, source)

    def retrieve_profile(self):
        if self._entry is not None:
            self._clear_profile()
            self._start(load_profile, self._source, self._entry)

    def _start(self, function, *args):
        self._database.setEnabled(False)
        self._filter_box.setEnabled(False)
        self._table.setEnabled(False)
        self._retrieve.setEnabled(False)
        self.setStatusMessage("Retrieving database…" if self._entry is None else "Retrieving profile…")
        self._watcher = FutureWatcher(parent=self)
        self._watcher.done.connect(self._finished)
        self._watcher.setFuture(self._executor.submit(function, *args))

    def _finished(self, future):
        self._watcher.deleteLater()
        self._watcher = None
        self._database.setEnabled(True)
        self._table.setEnabled(True)
        self.setStatusMessage("")
        try:
            result = future.result()
            if self._entry is None:
                validate_entries(result["profiles"])
                self._catalog = result
                self._build_date.setText(_build_date_label(result))
                self.reset_filters()
            else:
                self._preview(result)
        except Exception as error:
            if self._catalog is None:
                self._source_changed()
            self._show_error(error)
        finally:
            self._filter_box.setEnabled(self._catalog is not None)
            self._retrieve.setEnabled(self._entry is not None)

    def onDeleteWidget(self):
        if self._watcher is not None:
            self._watcher.done.disconnect(self._finished)
        self._executor.shutdown(wait=False, cancel_futures=True)
        super().onDeleteWidget()

    def reset_filters(self):
        for check, *fields in self._fields.values():
            check.setChecked(False)
            for field in fields:
                if isinstance(field, QLineEdit):
                    field.clear()
                else:
                    field.setCurrentIndex(0)
        self.apply_filters()

    def apply_filters(self):
        filters = {}
        try:
            for key, (check, *fields) in self._fields.items():
                if not check.isChecked():
                    continue
                if len(fields) == 1:
                    filters[key] = fields[0].currentText()
                else:
                    bounds = tuple(float(f.text()) if f.text().strip() else None for f in fields)
                    if bounds == (None, None):
                        raise ValueError(f"Enter a minimum or maximum for {check.text()}.")
                    filters[key] = bounds
            matches = filter_catalog(self._catalog, **filters)
        except ValueError as error:
            self._show_error(error)
            return
        self._filters = filters
        self._show_entries(matches)

    def _show_entries(self, entries):
        self._table.setSortingEnabled(False)
        self._table.clearSelection()
        self._table.setRowCount(0)
        self._select_entry()
        self._table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            rms = (entry.get("HEIGHT") or {}).get("RMS")
            values = [entry.get(key) for key in ("id", "OPTIC", "SURFACE_SHAPE", "SUBSTRATE", "RM", "RS")]
            for value, factor in ((entry.get("WIDTH"), 1e3), (entry.get("LENGTH"), 1e3), (rms, 1e9)):
                values.append(None if value is None else value * factor)
            values.append(entry.get("FACILITY"))
            for column, value in enumerate(values):
                item = QTableWidgetItem()
                item.setData(Qt.DisplayRole, "—" if value is None else value)
                if column == 0:
                    item.setData(Qt.UserRole, entry)
                self._table.setItem(row, column, item)
        self._table.setSortingEnabled(True)
        self._table.resizeColumnsToContents()
        self._tabs.setCurrentIndex(0)
        if self._catalog is not None:
            self._count.setText(f"{len(entries)} of {len(self._catalog['profiles'])} profiles")

    def _select_entry(self):
        rows = self._table.selectionModel().selectedRows()
        self._entry = rows[0].data(Qt.UserRole) if rows else None
        self._retrieve.setEnabled(self._entry is not None)
        self._metadata.setPlainText(metadata_text(self._entry) if self._entry else "Select a catalog entry.")
        self._clear_profile()

    def _clear_profile(self):
        self.setStatusMessage("")
        if self._profile is not None:
            self.Outputs.surface_data.send(None)
            self.Outputs.thickness_errors_data.send(None)
        self._profile = None
        self._save.setEnabled(False)
        self._summary.clear()
        for plot in (self._image, self._x_slope, self._y_slope):
            plot.clear()
            plot.setGraphTitle("")
        self._update_script()

    def _preview(self, profile):
        if profile["dabam"].OPTIC != self._entry["OPTIC"]:
            raise ValueError("The profile optic differs from the selected catalog entry.")
        for axis, key in (("x", "WIDTH"), ("y", "LENGTH")):
            span = self._entry.get(key)
            if span is not None and not np.isclose(np.ptp(profile[axis]), span, rtol=1e-10, atol=0):
                raise ValueError(f"Profile {key.lower()} differs from the summary. Refresh the database.")
        z = profile["z"]
        low, high = _percentile_limits(z)
        self._draw_map(self._image, profile["x"], profile["y"], z, "Height [m]",
                       colormap=Colormap(name="viridis", vmin=low, vmax=high))
        self._draw_slopes(profile)
        self._summary.setText(f"{self._entry['id']}  ·  {z.shape[1]} × {z.shape[0]} samples  ·  "
                              f"{np.isnan(z).sum()} NaNs  ·  {format_height_statistics(z)}")
        if self.automatic_name:
            self.output_path = self._entry["path"]
        self._profile = profile
        self._save.setEnabled(True)
        self._tabs.setCurrentWidget(self._image_tab)
        self._update_script()

    def _edited(self):
        self.automatic_name = False
        self._update_script()

    def _choose_output(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save Profile", self.output_path,
                                               "HDF5 (*.h5 *.hdf5 *.hdf)", options=QFileDialog.DontConfirmOverwrite)
        if path:
            self.output_path = path
            self._edited()

    def _destination(self):
        if not self.output_path.strip():
            return None
        path = Path(self.output_path).expanduser().absolute()
        return path if path.suffix else path.with_suffix(".h5")

    def _update_script(self):
        if self._catalog is None:
            self._script.set_code("# Retrieve a database to start a search.\n")
            return
        entry = self._entry if self._profile is not None else None
        self._script.set_code(catalog_script(self._source, self._filters, entry, self._destination(), self.fill_nan))

    def save_surface(self):
        if self._profile is None:
            return
        if not self.output_path.strip():
            self._choose_output()
        destination = self._destination()
        if destination is None:
            return
        surface = self._profile
        if self.fill_nan:
            surface = {**surface, "z": np.where(np.isnan(surface["z"]), 0.0, surface["z"])}
        try:
            try:
                io.write_height_profile(destination, surface, dabam=surface["dabam"])
            except FileExistsError:
                answer = QMessageBox.question(self, "Replace file?", f"Replace {destination}?",
                                              QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if answer != QMessageBox.Yes:
                    return
                io.write_height_profile(destination, surface, dabam=surface["dabam"], overwrite=True)
            path = str(destination)
            self.output_path = path
            self.Outputs.surface_data.send(Dabam2DSurfaceData(
                xx=surface["x"], yy=surface["y"], zz=surface["z"], surface_data_file=path,
                recipe=SurfaceRecipe(source_path=path, legacy=True),
            ))
            self.Outputs.thickness_errors_data.send(
                OasysThicknessErrorsData(thickness_error_profile_data_files=[path])
            )
            self.setStatusMessage("Saved and sent")
            self._update_script()
        except (OSError, ValueError, TypeError) as error:
            self._show_error(error)


add_widget_parameters_to_module(__name__)
