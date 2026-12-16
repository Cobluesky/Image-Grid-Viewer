from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path

from PySide6.QtCore import QLockFile, QStandardPaths, QSaveFile, QIODevice, Signal
from PySide6.QtWidgets import (
    QComboBox, QGroupBox, QHBoxLayout, QInputDialog, QMessageBox, QPushButton, QVBoxLayout,
)

from app.core.grid import GridConfig
from app.core.image_region import PixelBounds


def decode_model(data, original):
    if data["size"] != [original.width, original.height]:
        raise ValueError("Image dimensions do not match this model.")

    def rect(values, frame):
        box = PixelBounds(**values)
        if (not all(type(v) is int for v in values.values())
                or not 0 <= box.left < box.right <= frame.width
                or not 0 <= box.top < box.bottom <= frame.height):
            raise ValueError("Invalid model rectangle")
        return box

    crop = rect(data["crop"], original)
    rois = [rect(r, crop) if r is not None else None for r in data["rois"]]
    grid = GridConfig(**data["grid"])
    if type(grid.columns) is not int or type(grid.rows) is not int:
        raise ValueError("Invalid grid dimensions")
    grid.validate()
    if len(rois) != 2 or grid.columns < sum(bool(r) for r in rois):
        raise ValueError("Invalid model layout")
    return crop, rois, grid


class ModelPanel(QGroupBox):
    requested = Signal(dict)

    def __init__(self, capture):
        super().__init__("MODEL PRESETS")
        self.capture = capture
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericConfigLocation)
        self.path = Path(base) / "ImageGridViewer" / "models.json"
        layout = QVBoxLayout(self)
        self.list = QComboBox()
        self.list.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.list.setMinimumContentsLength(10)
        layout.addWidget(self.list)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.apply_button = QPushButton("Apply")
        self.add_button = QPushButton("Save as…")
        self.delete_button = QPushButton("Delete")
        for button in (self.apply_button, self.add_button, self.delete_button):
            buttons.addWidget(button)
        self.add_button.clicked.connect(self.save)
        self.apply_button.clicked.connect(self.apply)
        self.list.activated.connect(self.apply)
        self.delete_button.clicked.connect(self.delete)
        self.reload()

    def _read_records(self):
        records = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        if not isinstance(records, dict) or not all(isinstance(v, dict) for v in records.values()):
            raise ValueError("Invalid model file")
        return records

    def reload(self, selected=""):
        self.list.clear()
        try:
            self.records = self._read_records()
        except (OSError, ValueError) as error:
            self.setEnabled(False)
            self.setTitle("MODELS · Load failed")
            self.setToolTip(str(error))
            return
        self.setEnabled(True)
        self.list.addItems(sorted(self.records, key=str.casefold))
        self.list.setCurrentText(selected)
        self.apply_button.setEnabled(bool(self.records))
        self.delete_button.setEnabled(bool(self.records))

    def apply(self):
        if self.list.currentIndex() >= 0:
            self.requested.emit(self.records[self.list.currentText()])

    def save(self):
        snapshot = self.capture()
        if snapshot is None:
            QMessageBox.information(self, "Model", "Open an image first.")
            return
        name, ok = QInputDialog.getText(self, "Save model", "Model name:", text=self.list.currentText())
        name = name.strip()
        if not ok or not name:
            return
        if name in self.records and not self.confirm(f"Replace {name}?"):
            return
        original, crop, rois, grid = snapshot
        data = {"size": [original.width, original.height], "crop": asdict(crop),
                "rois": [asdict(r) if r else None for r in rois], "grid": asdict(grid)}
        self.write(name, data)

    def confirm(self, prompt):
        return QMessageBox.question(self, "Model", prompt) == QMessageBox.StandardButton.Yes

    def delete(self):
        name = self.list.currentText()
        if name and self.confirm(f"Delete {name}?"):
            self.write(name, None)

    def write(self, name, value):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            lock = QLockFile(str(self.path) + ".lock")
            if not lock.tryLock(0):
                raise OSError("Another window is saving models. Please retry.")
            try:
                records = self._read_records()
                conflict = records.get(name) != self.records.get(name)
                if not conflict:
                    if value is None:
                        del records[name]
                    else:
                        records[name] = value
                    data = json.dumps(records, ensure_ascii=False, indent=2).encode("utf-8")
                    file = QSaveFile(str(self.path))
                    if (not file.open(QIODevice.OpenModeFlag.WriteOnly)
                            or file.write(data) != len(data) or not file.commit()):
                        raise OSError(file.errorString())
            finally:
                lock.unlock()
            self.reload(name if value is not None else "")
            if conflict:
                QMessageBox.warning(self, "Model changed", "Models reloaded. Check the latest version before retrying.")
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, "Model save failed", str(error))
