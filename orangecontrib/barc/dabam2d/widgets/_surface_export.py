"""Common sidebar and HDF5 output for DABAM2D Save and Send widgets."""

from AnyQt.QtWidgets import QMessageBox, QScrollArea

from dabam2d import io
from oasys2.widget import gui as oasysgui
from oasys2.widget.util.widget_objects import OasysThicknessErrorsData

from ..utils.surface_recipe import Dabam2DSurfaceData, SurfaceRecipe
from ._metadata_editor import MetadataEditor


def export_tabs(control_area):
    tabs = oasysgui.tabWidget(control_area)
    settings = oasysgui.createTabPage(tabs, "Settings")
    contributor = oasysgui.createTabPage(tabs, "DABAM2D")
    editor = MetadataEditor()
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.NoFrame)
    scroll.setWidget(editor)
    contributor.layout().addWidget(scroll)
    control_area.layout().setStretchFactor(tabs, 1)
    return tabs, settings, editor


def input_metadata(data, path):
    """Prefer the signal record, including deliberate removal of metadata."""
    if hasattr(data, "dabam"):
        return data.dabam
    if path is not None and path.is_file() and path.suffix.lower() in (".h5", ".hdf5", ".hdf"):
        return io.read_height_profile(path, center=False)["dabam"]
    return None


def save_and_send(widget, destination, surface, *, recipe=None):
    """Use one validated contributor record for the file and both output signals."""
    path = str(destination)
    if recipe is None:
        recipe = SurfaceRecipe(source_path=path, legacy=True, dabam=widget._editor.record())
    try:
        io.write_height_profile(destination, surface, dabam=recipe.dabam)
    except FileExistsError:
        answer = QMessageBox.question(
            widget, "Replace file?", f"Replace {destination}?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return False
        io.write_height_profile(destination, surface, dabam=recipe.dabam, overwrite=True)

    widget.Outputs.surface_data.send(Dabam2DSurfaceData(
        xx=surface["x"], yy=surface["y"], zz=surface["z"], surface_data_file=path,
        meta=surface.get("meta"), recipe=recipe,
    ))
    widget.Outputs.thickness_errors_data.send(
        OasysThicknessErrorsData(thickness_error_profile_data_files=[path]),
    )
    widget.setStatusMessage("Saved and sent")
    return True
