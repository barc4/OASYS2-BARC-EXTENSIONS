"""Generate DABAM2D profiles from random or prescribed polynomial coefficients."""

import numpy as np
from orangewidget import gui
from orangewidget.settings import Setting

from dabam2d import synthetic, viz
from oasys2.canvas.util.canvas_util import add_widget_parameters_to_module
from oasys2.widget import gui as oasysgui

from ...utils.surface_fitting import parse_modes
from ._surface_generator import SurfaceGenerator


class OWDabam2DPolynomialSurface(SurfaceGenerator):
    name = "Polynomial Surface"
    id = "barc_dabam2d_polynomial_surface"
    description = "Generate a surface from random or prescribed polynomial coefficients"
    icon = "icons/function.png"
    priority = 1.7
    keywords = ["dabam2d", "synthetic", "polynomial", "legendre", "chebyshev", "zernike"]
    detail_title = "Coefficients"
    detail_script = "viz.plot_polynomial_coefficients(surface)"
    BASES = ("legendre", "chebyshev", "zernike_circular")

    basis = Setting(0)
    generation = Setting(0)
    modes_text = Setting("15")
    coefficients_text = Setting("")
    rms_nm = Setting(50.0)
    fill_nan = Setting(False)
    output_path = Setting("dabam2d_polynomial.h5")

    def _add_parameters(self, box):
        gui.comboBox(box, self, "basis", label="Basis", items=["Legendre", "Chebyshev", "Circular Zernike"],
                     orientation="horizontal", callback=self._changed)
        gui.comboBox(box, self, "generation", label="Generation", items=["Random", "User-defined"],
                     orientation="horizontal", callback=self._changed)
        modes = oasysgui.lineEdit(box, self, "modes_text", "Modes", valueType=str,
                                  orientation="horizontal", callback=self._changed)
        modes.setToolTip("15 selects modes 1–15. Use 1, 4, 6 for a list, or [6] for mode 6 alone.")
        self._random_box = oasysgui.widgetBox(box)
        self._number(self._random_box, "rms_nm", "RMS [nm]", float, self._changed)
        self._number(self._random_box, "seed", "Random seed", int, self._changed)
        self._explicit_box = oasysgui.widgetBox(box)
        edit = oasysgui.lineEdit(self._explicit_box, self, "coefficients_text", "Coefficients [nm]",
                                 valueType=str, orientation="horizontal", callback=self._changed)
        edit.setPlaceholderText("One per mode, e.g. 10, -5, 2")
        self._fill = gui.checkBox(box, self, "fill_nan", "Replace NaNs outside pupil with zeros",
                                  callback=self._changed)

    def _changed(self):
        self._random_box.setVisible(self.generation == 0)
        self._explicit_box.setVisible(self.generation == 1)
        self._fill.setVisible(self.BASES[self.basis] == "zernike_circular")
        super()._changed()

    def _generate(self, sx, sy, pitch, nx, ny):
        basis = self.BASES[self.basis]
        modes = parse_modes(self.modes_text)
        count = modes if isinstance(modes, int) else len(modes)
        if self.generation == 0:
            arguments = dict(rms=self.rms_nm * 1e-9, seed=self.seed)
        else:
            try:
                coefficients = [float(item) * 1e-9 for item in self.coefficients_text.split(",")]
            except ValueError:
                raise ValueError("Enter comma-separated coefficients in nm.") from None
            if len(coefficients) != count or not np.isfinite(coefficients).all():
                raise ValueError(f"Enter {count} finite coefficients in mode order.")
            arguments = dict(coefficients=coefficients)

        x = (np.arange(nx) - (nx - 1) / 2) * pitch
        y = (np.arange(ny) - (ny - 1) / 2) * pitch
        surface = synthetic.polynomial_surface(x, y, basis=basis, modes=modes, **arguments)
        lines = [
            "import numpy as np", "from dabam2d import io, synthetic, viz", "",
            f"nx, ny = {nx}, {ny}", f"pitch = {pitch!r}",
            "x = (np.arange(nx) - (nx - 1) / 2) * pitch",
            "y = (np.arange(ny) - (ny - 1) / 2) * pitch",
            "surface = synthetic.polynomial_surface(",
            f"    x, y, basis={basis!r}, modes={modes!r},",
            *(f"    {key}={value!r}," for key, value in arguments.items()), ")",
        ]
        if basis == "zernike_circular" and self.fill_nan:
            surface["z"][np.isnan(surface["z"])] = 0.0
            lines.append('surface["z"][np.isnan(surface["z"])] = 0.0')
        return surface, lines

    def _draw_detail(self, surface):
        viz.plot_polynomial_coefficients(surface, ax=self._figure.subplots())


add_widget_parameters_to_module(__name__)
