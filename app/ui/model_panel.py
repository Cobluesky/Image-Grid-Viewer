from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QLockFile, QStandardPaths, QSaveFile, QIODevice
from PySide6.QtWidgets import (
    QComboBox, QGroupBox, QHBoxLayout, QFileDialog, QInputDialog, QMessageBox, QPushButton, QVBoxLayout,
)

from PySide6.QtGui import QDesktopServices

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


def validated(data):
    if not isinstance(data, dict) or set(data) != {"size", "crop", "rois", "grid"}:
        raise ValueError("Select a single Image Grid Viewer preset.")
    size = data["size"]
    if (not isinstance(size, list) or len(size) != 2 or not isinstance(data["rois"], list)
            or any(type(n) is not int or n <= 0 for n in size)):
        raise ValueError("Invalid model dimensions")
    decode_model(data, PixelBounds(0, 0, *size))
    return data


def read_preset(path):
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("Preset exceeds 64 KiB")
    return validated(json.loads(raw.decode("utf-8-sig")))


FILE_ERRORS = (OSError, ValueError, TypeError, KeyError, RecursionError)


class ModelPanel(QGroupBox):
    def __init__(self, capture, apply_model):
        super().__init__("MODEL PRESETS")
        self.capture = capture
        self.apply_model = apply_model
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericConfigLocation)
        self.path = Path(base) / "ImageGridViewer" / "models.json"
        self.files = {}
        self.folder = Path.home()
        layout = QVBoxLayout(self)
        self.list = QComboBox()
        self.list.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.list.setMinimumContentsLength(10)
        layout.addWidget(self.list)
        self.apply_button = QPushButton("Apply")
        self.add_button = QPushButton("Save as…")
        self.load_button = QPushButton("Load…")
        self.remove_button = QPushButton("Remove")
        self.folder_button = QPushButton("Open folder")
        self.remove_button.setToolTip("Remove from this session only. Files are not deleted.")
        for row in ((self.load_button, self.add_button, self.apply_button),
                    (self.folder_button, self.remove_button)):
            buttons = QHBoxLayout()
            layout.addLayout(buttons)
            for button in row:
                buttons.addWidget(button)
        self.legacy_button = QPushButton("Export 2.0 model…")
        self.legacy_button.clicked.connect(self.export_legacy)
        layout.addWidget(self.legacy_button)
        self.add_button.clicked.connect(self.save)
        self.load_button.clicked.connect(self.load)
        self.apply_button.clicked.connect(self.apply)
        self.list.activated.connect(self.apply)
        self.remove_button.clicked.connect(self.remove)
        self.folder_button.clicked.connect(self.open_folder)
        self.list.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self):
        path = self.list.currentData()
        self.apply_button.setEnabled(path is not None)
        self.remove_button.setEnabled(path is not None)
        self.list.setToolTip(str(path) if path else "Load or drop a JSON preset")
        if path:
            self.folder = path.parent

    def _remember(self, path, data):
        if path not in self.files:
            self.list.addItem(path.stem, path)
            self.list.setItemData(self.list.count() - 1, str(path), Qt.ItemDataRole.ToolTipRole)
        self.files[path] = data
        self.list.setCurrentIndex(list(self.files).index(path))
        self.folder = path.parent

    def remove(self):
        index = self.list.currentIndex()
        if index >= 0:
            del self.files[self.list.currentData()]
            self.list.removeItem(index)

    def open_folder(self):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))):
            QMessageBox.warning(self, "Folder unavailable", str(self.folder))

    def load(self):
        name, _ = QFileDialog.getOpenFileName(self, "Load preset", str(self.folder), "Preset (*.json)")
        if name:
            self.load_path(Path(name))

    def load_path(self, path):
        try:
            data = read_preset(path)
            snapshot = self.capture()
            if snapshot:
                decode_model(data, snapshot[0])
        except FILE_ERRORS as error:
            QMessageBox.warning(self, "Cannot load preset", str(error))
            return
        if not snapshot or self.apply_model(data):
            self._remember(path, data)

    def apply(self):
        path = self.list.currentData()
        if path:
            self.load_path(path)

    @staticmethod
    def _legacy_entries(path):
        entries = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(entries, dict) or not entries:
            raise ValueError("No legacy presets found.")
        return {name: validated(data) for name, data in entries.items()}

    def export_legacy(self):
        try:
            entries = self._legacy_entries(self.path)
        except FILE_ERRORS:
            name, _ = QFileDialog.getOpenFileName(self, "Open 2.0 models.json", str(self.folder), "Library (*.json)")
            if not name:
                return
            try:
                entries = self._legacy_entries(Path(name))
            except FILE_ERRORS as error:
                QMessageBox.warning(self, "Cannot export model", str(error))
                return
        name, ok = QInputDialog.getItem(self, "Export 2.0 model", "Model:", sorted(entries), 0, False)
        if ok:
            self.save_data(entries[name])

    def save(self):
        snapshot = self.capture()
        if snapshot is None:
            QMessageBox.information(self, "Preset", "Open an image first.")
            return
        original, crop, rois, grid = snapshot
        data = {"size": [original.width, original.height], "crop": asdict(crop),
                "rois": [asdict(r) if r else None for r in rois], "grid": asdict(grid)}
        self.save_data(data)

    def save_data(self, data):
        name, _ = QFileDialog.getSaveFileName(self, "Save preset", str(self.folder / "preset.json"),
                                               "Preset (*.json)", options=QFileDialog.Option.DontConfirmOverwrite)
        if not name:
            return
        path = Path(name)
        if not path.suffix:
            path = path.with_suffix(".json")
        try:
            validated(data)
            if path.suffix.lower() != ".json" or path.resolve() == self.path.resolve():
                raise ValueError("Choose a separate .json file, not the legacy model library.")
            existing = read_preset(path) if path.exists() else None
            if path in self.files and existing != self.files[path]:
                raise ValueError("This preset changed on disk. Reload it or choose a new file.")
            if existing is not None:
                answer = QMessageBox.question(self, "Replace preset", f"Replace {path.name}?")
                if answer != QMessageBox.StandardButton.Yes:
                    return
            lock = QLockFile(str(path) + ".lock")
            if not lock.tryLock(0):
                raise OSError("Another window is saving this preset or the folder is not writable.")
            try:
                if (read_preset(path) if path.exists() else None) != existing:
                    raise ValueError("The file changed while saving. Please try again.")
                raw = json.dumps(data, indent=2).encode("utf-8")
                target = QSaveFile(str(path))
                if (not target.open(QIODevice.OpenModeFlag.WriteOnly) or target.write(raw) != len(raw)
                        or not target.commit()):
                    raise OSError(target.errorString())
            finally:
                lock.unlock()
            self._remember(path, data)
        except FILE_ERRORS as error:
            QMessageBox.warning(self, "Cannot save preset", str(error))
