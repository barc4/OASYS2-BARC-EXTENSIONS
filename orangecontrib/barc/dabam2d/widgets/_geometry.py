"""Default window geometry for the DABAM2D widget category."""


class Dabam2DWindowGeometry:
    """Set the opening size and migrate geometry saved before it was added."""

    settings_version = 2

    def __init__(self):
        super().__init__()
        available = self.screen().availableGeometry()
        self.resize(
            min(round(available.width() * 0.98), 1320),
            min(round(available.height() * 0.95), 720),
        )

    @classmethod
    def migrate_settings(cls, settings, version):
        super().migrate_settings(settings, version)
        if version < 2:
            settings["savedWidgetGeometry"] = None
