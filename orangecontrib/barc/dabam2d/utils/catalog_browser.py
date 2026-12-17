"""Presentation and standalone replay for DABAM2D catalog entries."""

from math import isfinite


def validate_entries(entries):
    """Check fields used for selection, numerical sorting and statistics."""
    ids = set()
    for entry in entries:
        identifier = entry.get("id")
        if type(identifier) not in (str, int) or identifier == "" or identifier in ids:
            raise ValueError("Catalog entries require unique IDs.")
        ids.add(identifier)
        if not isinstance(entry.get("OPTIC"), (str, type(None))) or not isinstance(entry.get("path"), str):
            raise ValueError(f"{identifier} has an invalid optic or profile path.")
        values = [entry.get(key) for key in ("RM", "RS", "WIDTH", "LENGTH")]
        for key in ("HEIGHT", "SLOPE_X", "SLOPE_Y"):
            stats = entry.get(key)
            if stats is not None:
                if not isinstance(stats, dict):
                    raise ValueError(f"{identifier} has invalid {key} statistics.")
                values.extend(stats.get(field) for field in ("PV", "RMS", "PV99_1"))
        for value in values:
            if value is not None and (type(value) not in (int, float) or not isfinite(value)):
                raise ValueError(f"{identifier} has an invalid dimension or statistic.")


def metadata_text(entry):
    """Align the catalog fields and map statistics for the Results font."""
    lines = [f"Profile: {entry['id']}", ""]

    def fields(items):
        for label, key in items:
            value = entry.get(key)
            lines.append(f"{label + ':':<20}{'—' if value is None else value}")

    fields([
        ("Optic", "OPTIC"), ("Surface shape", "SURFACE_SHAPE"), ("Data origin", "DATA_ORIGIN"),
        ("Substrate", "SUBSTRATE"), ("Coating", "COATING"),
        ("RM [m]", "RM"), ("RS [m]", "RS"), ("Thickness [m]", "THICK"),
        ("Focus direction", "FOCUS_DIR"), ("Width [m]", "WIDTH"), ("Length [m]", "LENGTH"),
    ])
    lines.append("")
    fields([
        ("Facility", "FACILITY"), ("Instrument", "INSTRUMENT"),
        ("Scan date", "SCAN_DATE"), ("Fabrication date", "FABRICATION_DATE"),
        ("Polishing", "POLISHING"), ("Added by", "USER_ADDED_BY"),
        ("Reference", "USER_REFERENCE"),
    ])
    lines.extend(["", f"{'Quantity':<16}{'PV':>14}{'PV (P99–P1)':>16}{'RMS':>18}"])
    for key, label, factor in (
        ("HEIGHT", "Height [nm]", 1e9),
        ("SLOPE_X", "X slope [µrad]", 1e6), ("SLOPE_Y", "Y slope [µrad]", 1e6),
    ):
        stats = entry.get(key) or {}
        values = []
        for field in ("PV", "PV99_1", "RMS"):
            value = stats.get(field)
            values.append("—" if value is None else f"{value * factor:.6g}")
        lines.append(f"{label:<16}{values[0]:>14}{values[1]:>16}{values[2]:>18}")
    return "\n".join(lines)


def catalog_script(source, filters, entry, output, fill_nan=False):
    """Replay the applied search and retrieve by ID independently of table order."""
    lines = ["from dabam2d import io, viz",
             "from dabam2d.catalog import filter_catalog, load_catalog, load_profile", "",
             f"source = {str(source)!r}", "catalog = load_catalog(source)"]
    arguments = "".join(f", {key}={value!r}" for key, value in filters.items())
    lines.append(f"matches = filter_catalog(catalog{arguments})")
    if entry is not None:
        lines.extend(["", f"entry = next(item for item in matches if item['id'] == {entry['id']!r})",
                      "profile = load_profile(source, entry)"])
        if output is not None:
            exported = "profile"
            if fill_nan:
                lines[:0] = ["import numpy as np", ""]
                lines.append('surface = {**profile, "z": np.where(np.isnan(profile["z"]), 0.0, profile["z"])}')
                exported = "surface"
            lines.append(f'io.write_height_profile({str(output)!r}, {exported}, dabam=profile["dabam"], overwrite=True)')
        lines.extend(["", "viz.plot_height_profile(profile, aspect_ratio=True)", "viz.show()"])
    return "\n".join(lines) + "\n"
