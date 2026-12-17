"""Runtime provenance for DABAM2D widget signals."""

from dataclasses import asdict, dataclass, replace

from dabam2d.metadata import DabamMetadata
from oasys2.widget.util.widget_objects import OasysSurfaceData


@dataclass(frozen=True)
class Operation:
    name: str
    arguments: tuple[tuple[str, str | int | float], ...]
    result: str = "surface"

    def script_line(self):
        arguments = "".join(f", {key}={value!r}" for key, value in self.arguments)
        return f"{self.result} = processing.{self.name}(surface{arguments})"


@dataclass(frozen=True)
class SurfaceRecipe:
    source_path: str | None
    axes_scale: float = 1.0
    height_scale: float = 1.0
    operations: tuple[Operation, ...] = ()
    output_path: str | None = None
    legacy: bool = False
    dabam: DabamMetadata | None = None

    def append(self, operation):
        return replace(self, operations=(*self.operations, operation))

    def python_script(self):
        lines = []
        if self.legacy:
            lines.append("# The upstream widget supplied no operation history.")
        if self.source_path is None:
            lines.append("# A standalone replay requires a readable upstream HDF5 file.")
            return "\n".join(lines) + "\n"

        lines.append("from dabam2d import io, processing, viz")
        if self.dabam is not None:
            lines.append("from dabam2d.metadata import DabamMetadata")
        lines.append("")
        if self.legacy:
            lines.append(f"surface = io.read_height_profile({self.source_path!r}, center=False)")
        else:
            lines.append(
                f"surface = io.read_height_profile({self.source_path!r}, "
                f"axes_scale={self.axes_scale!r}, height_scale={self.height_scale!r})"
            )
        lines.extend(operation.script_line() for operation in self.operations)
        lines.append("")
        if self.output_path is not None or self.dabam is not None:
            lines.extend(metadata_script(self.dabam))
        if self.output_path is not None:
            lines.append(f"io.write_height_profile({self.output_path!r}, surface, dabam=metadata, overwrite=True)")
        lines.append("viz.plot_height_profile(surface, aspect_ratio=False)")
        if self.operations and self.operations[-1].result == "cut":
            lines.append("viz.plot_height_cut(cut)")
        lines.append("viz.show()")
        return "\n".join(lines) + "\n"


def metadata_script(record, *, target="surface"):
    """Render the final contributor values, including explicitly cleared classes."""
    assign = f'{target}["dabam"] = metadata'
    if record is None:
        return ["metadata = None", assign]
    lines = ["metadata = DabamMetadata("]
    for key, value in asdict(record).items():
        if value is not None or key in ("OPTIC", "SURFACE_SHAPE"):
            lines.append(f"    {key}={value!r},")
    lines.extend([")", assign])
    return lines


def profile_load_loop(paths, axes_scale, height_scale, operations, *, initialize):
    """Generate a top-level loop that appends identically treated profiles."""
    lines = ["paths = [", *(f"    {path!r}," for path in paths), "]", ""]
    if initialize:
        lines.append("profiles = []")
    lines.extend((
        "for path in paths:",
        f"    surface = io.read_height_profile(path, axes_scale={axes_scale!r}, "
        f"height_scale={height_scale!r})",
        *(f"    {operation.script_line()}" for operation in operations),
        "    profiles.append(surface)",
    ))
    return lines


class Dabam2DSurfaceData(OasysSurfaceData):
    """OASYS-compatible surface with the widget operations that produced it."""

    def __init__(self, *, recipe, meta=None, **surface_data):
        super().__init__(**surface_data)
        self.recipe = recipe
        self.dabam = recipe.dabam
        self.meta = meta


@dataclass(frozen=True)
class HeightCutData:
    cut: dict
    recipe: SurfaceRecipe
