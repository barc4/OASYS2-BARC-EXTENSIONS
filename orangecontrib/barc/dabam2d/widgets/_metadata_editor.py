"""Reusable contributor form for a single DABAM2D profile."""

from AnyQt.QtCore import Signal
from AnyQt.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from dabam2d.metadata import DATA_ORIGINS, OPTICS, SURFACE_SHAPES, DabamMetadata
from oasys2.widget import gui as oasysgui


class MetadataEditor(QWidget):
    """Edit a per-profile record without saving contributor data in widget defaults."""

    changed = Signal()
    _choices = {"OPTIC": OPTICS, "SURFACE_SHAPE": SURFACE_SHAPES, "DATA_ORIGIN": DATA_ORIGINS}
    _lengths = ("RM", "RS", "THICK")

    def __init__(self):
        super().__init__()
        self.fields = {}
        self._loading = False
        layout = QVBoxLayout(self)
        layout.setSpacing(2)
        layout.setContentsMargins(0, 0, 0, 0)
        self._group("Optical Element", (
            ("OPTIC", "Optic"), ("SURFACE_SHAPE", "Surface shape"), ("DATA_ORIGIN", "Data origin"),
            ("RM", "RM [m]"), ("RS", "RS [m]"), ("THICK", "Thickness [m]"),
        ))
        self._group("Fabrication", (
            ("FABRICATION_DATE", "Fabrication date"), ("SUBSTRATE", "Substrate"),
            ("COATING", "Coating"), ("POLISHING", "Polishing"),
        ))
        self._group("Metrology", (
            ("FACILITY", "Facility"), ("INSTRUMENT", "Instrument"), ("SCAN_DATE", "Scan date"),
        ))
        self._group("Contributor", (("USER_REFERENCE", "User reference"), ("USER_ADDED_BY", "Added by")))
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setVisible(False)
        layout.addWidget(self.notice)
        layout.addStretch()
        self.set_record(None)

    def _group(self, title, rows):
        box = oasysgui.widgetBox(self, title)
        form = QFormLayout()
        form.setVerticalSpacing(2)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        box.layout().addLayout(form)
        for key, label in rows:
            if key in self._choices:
                field = QComboBox()
                field.addItems(("", *self._choices[key]))
                field.currentTextChanged.connect(self._edited)
            else:
                field = QLineEdit()
                if key.endswith("_DATE"):
                    field.setPlaceholderText("YYYY, YYYY-MM or YYYY-MM-DD")
                if key in self._lengths:
                    field.setToolTip("Metres, including scientific notation. Leave blank if unknown.")
                field.textChanged.connect(self._edited)
            self.fields[key] = field
            form.addRow(label, field)

    def _edited(self):
        if not self._loading:
            self.changed.emit()

    def set_record(self, record):
        self._loading = True
        try:
            if record is None:
                record = DabamMetadata()
            for key, field in self.fields.items():
                value = getattr(record, key)
                text = "" if value is None else str(value)
                if key in self._choices:
                    field.setCurrentText(text)
                else:
                    field.setText(text)
            self.notice.hide()
        finally:
            self._loading = False
        self.changed.emit()

    def record(self):
        """Keep valid zeros and distinguish an empty form from an incomplete edit."""
        values = {}
        errors = []
        for key, field in self.fields.items():
            text = field.currentText() if key in self._choices else field.text().strip()
            values[key] = None
            if not text:
                continue
            try:
                value = float(text) if key in self._lengths else text
                DabamMetadata(**{key: value})
            except ValueError:
                errors.append(key)
            else:
                values[key] = value

        record = DabamMetadata(**values)
        if errors:
            self.notice.show()
            message = "Check " + ", ".join(errors) + "."
            if record.is_empty():
                self.notice.setText(message + " No valid metadata to export.")
                return None
            self.notice.setText(message)
            raise ValueError(message + " Correct or clear these fields before saving.")
        self.notice.hide()
        return None if record.is_empty() else record
