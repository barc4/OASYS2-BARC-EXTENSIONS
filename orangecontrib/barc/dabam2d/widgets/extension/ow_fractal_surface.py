"""Generate DABAM2D rough surfaces from an isotropic power-law spectrum."""

from orangewidget.settings import Setting

from dabam2d import spectral, synthetic, viz
from oasys2.canvas.util.canvas_util import add_widget_parameters_to_module

from ._surface_generator import SurfaceGenerator


class OWDabam2DFractalSurface(SurfaceGenerator):
    name = "Fractal Surface"
    id = "barc_dabam2d_fractal_surface"
    description = "Generate random roughness with a prescribed RMS and radial PSD slope"
    icon = "icons/pattern.png"
    priority = 1.8
    keywords = ["dabam2d", "synthetic", "fractal", "roughness", "psd", "spectrum"]
    detail_title = "Spectrum"
    detail_script = "viz.plot_psd_curve(spectral.psd_radial(surface), show_cumulative=True)"

    rms_nm = Setting(2.0)
    psd_slope = Setting(-3.0)
    rolloff = Setting(500.0)
    output_path = Setting("dabam2d_fractal.h5")

    def _add_parameters(self, box):
        self._number(box, "rms_nm", "RMS [nm]", float, self._changed)
        self._number(box, "psd_slope", "PSD slope", float, self._changed)
        rolloff = self._number(box, "rolloff", "Roll-off frequency [m⁻¹]", float, self._changed)
        rolloff.setToolTip("Cycles per metre. Set to zero to disable roll-off.")
        self._number(box, "seed", "Random seed", int, self._changed)

    def _generate(self, sx, sy, pitch, nx, ny):
        rms = self.rms_nm * 1e-9
        surface = synthetic.fractal_surface(sx, sy, pitch, rms=rms, psd_slope=self.psd_slope,
                                            rolloff=self.rolloff, seed=self.seed)
        lines = [
            "from dabam2d import io, spectral, synthetic, viz", "",
            "surface = synthetic.fractal_surface(",
            f"    size_x={sx!r}, size_y={sy!r}, pixel_size={pitch!r},",
            f"    rms={rms!r}, psd_slope={self.psd_slope!r}, rolloff={self.rolloff!r}, seed={self.seed},",
            ")",
        ]
        return surface, lines

    def _draw_detail(self, surface):
        axes = tuple(self._figure.subplots(2, 1, sharex=True, height_ratios=(2, 1)))
        viz.plot_psd_curve(spectral.psd_radial(surface), show_cumulative=True, ax=axes)


add_widget_parameters_to_module(__name__)
