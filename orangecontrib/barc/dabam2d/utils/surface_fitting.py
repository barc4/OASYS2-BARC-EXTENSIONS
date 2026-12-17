"""Surface fitting parameters, results, and standalone replay."""

import re

import h5py
import numpy

from dabam2d import fitting

from .surface_recipe import metadata_script
from .surface_statistics import height_statistics


def parse_modes(text):
    """Distinguish a highest mode from an explicit list, including [6]."""
    text = text.strip()
    if re.fullmatch(r"[1-9][0-9]*", text):
        return int(text)
    bracketed = text.startswith("[") and text.endswith("]")
    if bracketed:
        text = text[1:-1]
    pieces = [piece.strip() for piece in text.split(",")]
    if (bracketed or len(pieces) > 1) and all(re.fullmatch(r"[1-9][0-9]*", p) for p in pieces):
        modes = [int(p) for p in pieces]
        if len(set(modes)) == len(modes):
            return modes
    raise ValueError("Enter a highest mode (15) or distinct modes (1, 4, 6 or [6]).")


def read_saved_surface(path):
    """Read the exact grid written by an upstream DABAM2D widget."""
    with h5py.File(path, "r") as file:
        group = file["surface_file"]
        return {key.lower(): group[key][()] for key in "XYZ"}


def fit_surfaces(surface, function, arguments):
    fit = getattr(fitting, function)(surface, **arguments)
    # A finite corner outside a circular fit is still a measured height.
    residual_z = surface["z"] - numpy.where(numpy.isfinite(fit["z"]), fit["z"], 0.0)
    return fit, {**fit, "z": residual_z}


def fit_statistics(profile, fit, residual):
    """Compare all maps on the common finite fit support, in nanometres."""
    finite = numpy.isfinite(profile["z"])
    valid = finite & numpy.isfinite(fit["z"]) & numpy.isfinite(residual["z"])
    count = int(valid.sum())
    if not count:
        return count, int(finite.sum()), ()

    rows = [height_statistics(surface["z"][valid]) for surface in (profile, fit, residual)]
    return count, int(finite.sum()), rows


def fitting_script(source, function, arguments, selected, output, fill_nan, *, dabam=None, center=True):
    if source is None:
        return "# A standalone replay requires the upstream saved surface file.\n"

    parameters = "".join(f", {key}={value!r}" for key, value in arguments.items())
    lines = [
        "import numpy as np",
        "",
        "from dabam2d import fitting, io, viz",
        "from dabam2d.metadata import DabamMetadata",
        "",
        f"profile = io.read_height_profile({str(source)!r}, axes_scale=1.0, height_scale=1.0, center={center!r})",
        "",
        f"fit = fitting.{function}(profile{parameters})",
        "residual_z = profile['z'] - np.where(np.isfinite(fit['z']), fit['z'], 0.0)",
        "residual = {**fit, 'z': residual_z}",
        "",
        f"surface = {selected}",
    ]
    if fill_nan:
        lines.append("surface = {**surface, 'z': np.where(np.isnan(surface['z']), 0.0, surface['z'])}")
    lines.extend(metadata_script(dabam))
    if output is not None:
        lines.append(f"io.write_height_profile({str(output)!r}, surface, dabam=metadata, overwrite=True)")
    lines.extend((
        "",
        'for label, result in (("Profile", profile), ("Fit", fit), ("Residual", residual)):',
        "    _, ax = viz.plot_height_profile(result, aspect_ratio=True)",
        "    ax.set_title(label)",
        "",
    ))
    if function == "fit_polynomial":
        lines.append("viz.plot_polynomial_coefficients(fit)")
    lines.append("viz.show()")
    return "\n".join(lines) + "\n"
