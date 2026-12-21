from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QLockFile, QStandardPaths, QSaveFile, QIODevice
from PySide6.QtWidgets import (
    QComboBox, QLabel, QGroupBox, QHBoxLayout, QFileDialog, QInputDialog, QMessageBox, QPushButton, QVBoxLayout,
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


MAX_BYTES = 8 * 1024 * 1024


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if not key.strip() or key in result or "\x00" in key:
            raise ValueError("Blank or duplicate model name or field")
        key.encode("utf-8")
        result[key] = value
    return result


def read_models(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Library exceeds 8 MiB")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys)
    if not isinstance(data, dict) or not data:
        raise ValueError("No models found")
    if isinstance(data.get("size"), list):
        return validated(data)
    return {name: validated(model) for name, model in data.items()}


FILE_ERRORS = (OSError, ValueError, TypeError, KeyError, RecursionError)


class ModelPanel(QGroupBox):
    def __init__(self, capture, apply_model):
        super().__init__("MODEL PRESETS")
        self.capture = capture
        self.apply_model = apply_model
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericConfigLocation)
        self.path = Path(base) / "ImageGridViewer" / "models.json"
        self.files = {}
        self.records = {}
        self.single_paths = {}
        self.dirty = False
        self.folder = Path.home()
        layout = QVBoxLayout(self)
        self.list = QComboBox()
        self.list.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.list.setMinimumContentsLength(10)
        layout.addWidget(self.list)
        self.apply_button = QPushButton("Apply")
        self.status = QLabel()
        layout.addWidget(self.status)
        self.add_button = QPushButton("Add…")
        self.export_button = QPushButton("Export all…")
        self.single_button = QPushButton("Save single…")
        self.load_button = QPushButton("Import…")
        self.remove_button = QPushButton("Remove")
        self.folder_button = QPushButton("Open folder")
        self.load_button.setToolTip("Import a whole library or add a single 2.1 preset")
        self.add_button.setToolTip("Add the current layout by name. Reuse a name to update it.")
        self.export_button.setToolTip("Save all models in the list to one JSON file")
        self.remove_button.setToolTip("Remove from this session only. Files are not deleted.")
        for row in ((self.load_button, self.export_button),
                    (self.add_button, self.apply_button, self.remove_button),
                    (self.single_button, self.folder_button)):
            buttons = QHBoxLayout()
            layout.addLayout(buttons)
            for button in row:
                buttons.addWidget(button)
        self.legacy_button = QPushButton("Export 2.0 model…")
        self.legacy_button.clicked.connect(self.export_legacy)
        layout.addWidget(self.legacy_button)
        self.add_button.clicked.connect(self.add_model)
        self.single_button.clicked.connect(self.save)
        self.export_button.clicked.connect(self.export_all)
        self.load_button.clicked.connect(self.load)
        self.apply_button.clicked.connect(self.apply)
        self.list.activated.connect(self.apply)
        self.remove_button.clicked.connect(self.remove)
        self.folder_button.clicked.connect(self.open_folder)
        self.list.currentIndexChanged.connect(self._sync)
        self._sync()

    def can_discard(self):
        if not self.dirty:
            return True
        buttons = QMessageBox.StandardButton
        choice = QMessageBox.question(self, "Unsaved models", "Export all models before continuing?",
                                      buttons.Save | buttons.Discard | buttons.Cancel, buttons.Cancel)
        if choice == buttons.Save:
            self.export_all()
            return not self.dirty
        return choice == buttons.Discard

    def _sync(self):
        count = len(self.records)
        self.status.setText(("1 model" if count == 1 else f"{count} models") + (" · Not exported" if self.dirty else ""))
        self.apply_button.setEnabled(bool(count))
        self.remove_button.setEnabled(bool(count))
        self.export_button.setEnabled(bool(count))
        self.list.setToolTip(self.list.currentText())

    def _show_records(self, selected):
        self.list.clear()
        self.list.addItems(list(self.records))
        self.list.setCurrentText(selected)
        self._sync()

    def _remember(self, path, data):
        self.files[path] = data
        self.folder = path.parent
        name = next((key for key, source in self.single_paths.items() if source == path), None)
        if name is None:
            name = path.stem
            suffix = 2
            while name in self.records:
                name = f"{path.stem} ({suffix})"
                suffix += 1
        if self.records and self.records.get(name) != data:
            self.dirty = True
        self.records[name] = data
        self.single_paths[name] = path
        self._show_records(name)

    def remove(self):
        name = self.list.currentText()
        if name in self.records:
            del self.records[name]
            self.single_paths.pop(name, None)
            self.dirty = bool(self.records)
            self._show_records("")

    def open_folder(self):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))):
            QMessageBox.warning(self, "Folder unavailable", str(self.folder))

    def load(self):
        name, _ = QFileDialog.getOpenFileName(self, "Import models", str(self.folder), "Preset (*.json)")
        if name:
            self.load_path(Path(name))

    def load_path(self, path):
        try:
            data = read_models(path)
            if not isinstance(data.get("size"), list):
                if not self.can_discard():
                    return
                if read_models(path) != data:
                    raise ValueError("Library changed during import. Please try again.")
                self.records = data.copy()
                self.single_paths.clear()
                self.files[path] = data
                self.folder = path.parent
                self.dirty = False
                self._show_records(next(iter(data)))
                return
            snapshot = self.capture()
            if snapshot:
                decode_model(data, snapshot[0])
        except FILE_ERRORS as error:
            QMessageBox.warning(self, "Cannot load preset", str(error))
            return
        if not snapshot or self.apply_model(data):
            self._remember(path, data)

    def apply(self):
        name = self.list.currentText()
        if name in self.single_paths:
            self.load_path(self.single_paths[name])
        elif name in self.records:
            self.apply_model(self.records[name])

    @staticmethod
    def _legacy_entries(path):
        entries = read_models(path)
        if isinstance(entries.get("size"), list):
            raise ValueError("No legacy presets found.")
        return entries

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

    def add_model(self):
        data = self.current_data()
        if data is None:
            return
        name, ok = QInputDialog.getText(self, "Add model", "Model name:")
        name = name.strip()
        if not ok or not name:
            return
        if name in self.records:
            if QMessageBox.question(self, "Update model", f"Replace {name}?") != QMessageBox.StandardButton.Yes:
                return
        self.records[name] = data
        self.single_paths.pop(name, None)
        self.dirty = True
        self._show_records(name)

    def export_all(self):
        if self.records:
            self.save_data(self.records.copy(), library=True)

    def save(self):
        data = self.current_data()
        if data is not None:
            self.save_data(data)

    def current_data(self):
        snapshot = self.capture()
        if snapshot is None:
            QMessageBox.information(self, "Preset", "Open an image first.")
            return
        original, crop, rois, grid = snapshot
        data = {"size": [original.width, original.height], "crop": asdict(crop),
                "rois": [asdict(r) if r else None for r in rois], "grid": asdict(grid)}
        return data

    def save_data(self, data, library=False):
        name, _ = QFileDialog.getSaveFileName(self, "Export all models" if library else "Save preset",
                                               str(self.folder / ("models.json" if library else "preset.json")),
                                               "Preset (*.json)", options=QFileDialog.Option.DontConfirmOverwrite)
        if not name:
            return
        path = Path(name)
        if not path.suffix:
            path = path.with_suffix(".json")
        try:
            if library:
                for model_name, model in unique_keys(data.items()).items():
                    try:
                        validated(model)
                    except FILE_ERRORS as error:
                        raise ValueError(f"Invalid model: {model_name}. Check its layout before exporting.") from error
            else:
                validated(data)
            if path.suffix.lower() != ".json" or path.resolve() == self.path.resolve():
                raise ValueError("Choose a separate .json file, not the legacy model library.")
            existing = read_models(path) if path.exists() else None
            if existing is not None and isinstance(existing.get("size"), list) == library:
                raise ValueError("Choose a different file. Single models and libraries cannot replace each other.")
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
                if (read_models(path) if path.exists() else None) != existing:
                    raise ValueError("The file changed while saving. Please try again.")
                raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
                if len(raw) > MAX_BYTES:
                    raise ValueError("Library exceeds 8 MiB")
                target = QSaveFile(str(path))
                if (not target.open(QIODevice.OpenModeFlag.WriteOnly) or target.write(raw) != len(raw)
                        or not target.commit()):
                    raise OSError(target.errorString())
            finally:
                lock.unlock()
            if library:
                self.files[path] = data
                self.single_paths.clear()
                self.folder = path.parent
                self.dirty = False
                self._sync()
            else:
                self._remember(path, data)
        except FILE_ERRORS as error:
            QMessageBox.warning(self, "Cannot save preset", str(error))
