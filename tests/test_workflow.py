import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if os.name != "nt":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pyvips
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from app.core.image_region import PixelBounds
from app.ui.main_window import MainWindow


class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config = patch("app.ui.model_panel.QStandardPaths.writableLocation", return_value=tmp.name)
        config.start()
        self.addCleanup(config.stop)
        self.folder = Path(tmp.name)
        self.path = self.folder / "image.png"
        pyvips.Image.xyz(600, 400)[0].cast("ushort").pngsave(str(self.path), bitdepth=16)
        self.w = MainWindow()
        self.addCleanup(self.w.close)
        self.addCleanup(setattr, self.w.models, "dirty", False)
        self.addCleanup(self.w._preview_pool.waitForDone)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "")):
            self.w._open_image()
        self.w.columns_input.setValue(6)
        self.w.rows_input.setValue(4)

    def preview(self):
        self.w._preview_pool.waitForDone()
        self.app.processEvents()
        return self.w.zoom_panel

    def test_margin_uses_original_pixels_and_clips_at_edges(self):
        w = self.w
        w._handle_canvas_click(0, 1, 1)
        self.assertEqual(self.preview()._pixmap.width(), 110)
        with patch.object(w.canvas, "get_crop_bounds", return_value=PixelBounds(50, 50, 550, 350)):
            w._apply_crop()
        w.columns_input.setValue(5)
        w.rows_input.setValue(3)
        w._handle_canvas_click(0, 1, 1)
        panel = self.preview()
        out = self.folder / "out.png"
        self.assertTrue(panel._save_handler(str(out), "PNG"))
        result = pyvips.Image.new_from_file(str(out))
        self.assertEqual((result.width, result.height, result(0, 0)), (120, 120, [40]))
        self.assertEqual(panel._pixmap.width(), result.width)

    def test_preview_fits_after_resize(self):
        from app.ui.zoom_panel import ZoomPanel
        panel = ZoomPanel()
        self.addCleanup(panel.close)
        panel.set_zoom_pixmap(QPixmap(4000, 2000))
        panel.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        panel.show()
        for width in (320, 500):
            panel.resize(width, 350)
            self.app.processEvents()
            shown = panel._image_label.pixmap()
            self.assertLessEqual(shown.width(), panel.width())
            self.assertGreater(shown.width(), width - 40)
            self.assertAlmostEqual(shown.width() / shown.height(), 2, delta=0.02)

    def test_theme_and_splitter(self):
        w = self.w
        self.assertTrue(hasattr(w, "splitter"))
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.show()
        before = w.splitter.sizes()[0]
        w.splitter.setSizes([700, 500])
        self.assertLess(w.splitter.sizes()[0], before)
        dark = w.styleSheet()
        w.theme.setCurrentText("Light")
        self.assertNotEqual(w.styleSheet(), dark)
        w.theme.setCurrentText("Dark")
        self.assertEqual(w.styleSheet(), dark)
        w.canvas._tile_pool.waitForDone()

    def test_detail_restores_view(self):
        w = self.w
        c = w.canvas
        c.resize(900, 650)
        c.reset_view()
        before = c._image_rect()
        for escape in (True, False):
            QTest.mouseDClick(c, Qt.MouseButton.LeftButton, pos=before.center().toPoint())
            self.preview()
            self.assertTrue(hasattr(w, "detail"))
            self.assertTrue(w.detail.isVisible())
            self.assertIsNotNone(w.detail.image.original)
            self.assertAlmostEqual(w.detail.width() / w.screen().availableGeometry().width(), .7, delta=.02)
            if escape:
                QTest.keyClick(w.detail, Qt.Key.Key_Escape)
            else:
                w.detail.back.click()
            self.assertFalse(w.detail.isVisible())
            self.assertEqual(c._image_rect(), before)

    def test_named_model_round_trip(self):
        w = self.w
        self.assertTrue(hasattr(w, "models"))
        crop = PixelBounds(40, 20, 500, 350)
        with patch.object(w.canvas, "get_crop_bounds", return_value=crop):
            w._apply_crop()
        w.columns_input.setValue(12)
        w.rows_input.setValue(16)
        for idx, controls, x in [(1, w.roi1_coords, 10), (2, w.roi2_coords, 250)]:
            controls["left"].setValue(x)
            controls["right"].setValue(x + 180)
            controls["bottom"].setValue(300)
            w._apply_roi_from_inputs(idx)
        rois = w.canvas.get_rois()
        path = self.folder / "모델 A.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            w.models.single_button.click()
        self.assertTrue(path.exists())
        self.assertFalse(w.models.path.exists())
        self.assertEqual(set(json.loads(path.read_text(encoding="utf-8"))), {"size", "crop", "rois", "grid"})
        w.models.remove_button.click()
        self.assertTrue(path.exists())
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            w.models.load_button.click()
        self.assertEqual(w.models.list.currentText(), "모델 A")
        w._clear_rois()
        w.columns_input.setValue(2)
        w.rows_input.setValue(2)
        with patch.object(w.canvas, "get_crop_bounds", return_value=PixelBounds(0, 0, 50, 50)):
            w._apply_crop()
        w.models.apply_button.click()
        self.assertEqual(w._image_source.bounds, crop)
        self.assertEqual(w.canvas.get_rois(), rois)
        self.assertEqual((w.state.grid.columns, w.state.grid.rows), (12, 16))
        w._handle_canvas_click(2, 7, 1)
        self.assertTrue(self.preview()._save_button.isEnabled())

    def test_preview_visible_without_sidebar_scroll(self):
        w = self.w
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.show()
        self.app.processEvents()
        self.assertFalse(w.zoom_panel.visibleRegion().isEmpty())

    def test_click_in_roi_gap_does_not_export_a_full_grid_cell(self):
        w = self.w
        w.canvas.resize(900, 650)
        w.canvas.reset_view()
        w.canvas.set_rois([PixelBounds(0, 0, 200, 400), PixelBounds(400, 0, 600, 400)])
        QTest.mouseClick(w.canvas, Qt.MouseButton.LeftButton, pos=w.canvas._image_rect().center().toPoint())
        self.assertFalse(w.state.selection_active)

    def test_bmp_export_with_margin(self):
        self.w._handle_canvas_click(0, 2, 2)
        out = self.folder / "cell.bmp"
        save = self.preview()._save_handler
        assert save is not None
        self.assertTrue(save(str(out), "BMP"))
        self.assertEqual(QPixmap(str(out)).width(), 120)

    def test_model_data_is_isolated(self):
        self.assertIn(self.folder, self.w.models.path.parents)

    def test_concurrent_model_updates(self):
        from app.ui.model_panel import ModelPanel
        a = self.w.models
        b = ModelPanel(self.w._capture_model, self.w._apply_model)
        path = self.folder / "shared.json"
        from PySide6.QtWidgets import QMessageBox
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            a.save()
            self.assertTrue(path.exists())
            b.load_path(path)
            self.w.columns_input.setValue(8)
            a.save()
            latest = path.read_bytes()
            self.w.columns_input.setValue(9)
            with patch("PySide6.QtWidgets.QMessageBox.warning") as warn:
                b.save()
                warn.assert_called_once()
            self.assertEqual(path.read_bytes(), latest)

    def test_adjacent_roi_boundary(self):
        from PySide6.QtCore import QPointF
        canvas = self.w.canvas
        canvas.set_rois([PixelBounds(0, 0, 300, 400), PixelBounds(300, 0, 600, 400)])
        self.assertEqual(canvas._map_point_to_grid(QPointF(300, 50)), (2, 4, 1))
        self.assertEqual(canvas._map_point_to_grid(QPointF(300, 400))[0], 0)

    def test_detail_status_survives_resize(self):
        detail = self.w.detail
        detail.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        detail.show_module(self.w.screen(), "Test")
        self.app.processEvents()
        self.assertEqual(detail.image.text(), "Loading…")
        detail.image.setText("Preview unavailable")
        detail.resize(500, 400)
        self.app.processEvents()
        self.assertEqual(detail.image.text(), "Preview unavailable")

    def test_export_legacy_without_modifying_library(self):
        panel = self.w.models
        target = self.folder / "export.json"
        data = {"size": [600, 400], "grid": {"columns": 12, "rows": 4},
                "crop": {"left": 10, "top": 5, "right": 580, "bottom": 300}, "rois": [None, None]}
        library = json.dumps({"A": data}).encode()
        panel.path.parent.mkdir(parents=True, exist_ok=True)
        panel.path.write_bytes(library)
        self.assertTrue(hasattr(panel, "legacy_button"))
        with patch("PySide6.QtWidgets.QInputDialog.getItem", return_value=("A", True)), \
                patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            panel.legacy_button.click()
        self.assertEqual(panel.path.read_bytes(), library)
        self.assertEqual(json.loads(target.read_text()), data)
        panel.apply_button.click()
        self.assertEqual(self.w.state.grid.columns, 12)

    def test_drop_preset(self):
        from PySide6.QtCore import QMimeData, QPointF, QUrl
        from PySide6.QtGui import QDragEnterEvent, QDropEvent
        w = self.w
        target = self.folder / "drop.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            w.models.save()
        w.columns_input.setValue(2)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(target))])
        for kind in (QDragEnterEvent, QDropEvent):
            event = kind(QPointF(20, 20), Qt.DropAction.CopyAction, mime,
                         Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            self.app.sendEvent(w, event)
            self.assertTrue(event.isAccepted())
        self.assertEqual(w.state.grid.columns, 6)

    def test_cancel_and_unsafe_files_leave_state_intact(self):
        from PySide6.QtWidgets import QMessageBox
        panel = self.w.models
        path = self.folder / "standalone.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
            panel.save()
        self.assertEqual(panel.list.count(), 0)
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            panel.save()
        valid = json.loads(path.read_bytes())
        bad = self.folder / "bad.json"
        before = self.w._capture_model()
        for text in ("{", "{}", json.dumps({**valid, "size": [800, 600]}),
                     json.dumps({**valid, "rois": [None]}), json.dumps({**valid, "rois": [{}, None]})):
            bad.write_text(text)
            with patch("PySide6.QtWidgets.QMessageBox.warning") as warn:
                panel.load_path(bad)
                warn.assert_called_once()
            self.assertEqual(self.w._capture_model(), before)
            self.assertEqual(panel.list.count(), 1)
        self.w.columns_input.setValue(10)
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")), \
                patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            panel.save()
        self.assertEqual(json.loads(path.read_bytes()), valid)

    def test_failed_apply_does_not_authorize_overwrite(self):
        from PySide6.QtWidgets import QMessageBox
        panel = self.w.models
        path = self.folder / "updated.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")), \
                patch.object(QMessageBox, "warning"), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            panel.save()
            data = json.loads(path.read_bytes())
            data["grid"]["columns"] = 12
            path.write_text(json.dumps(data))
            with patch("app.ui.main_window.TiledImageSource", side_effect=OSError("missing")):
                panel.apply()
            self.assertEqual(self.w.state.grid.columns, 6)
            panel.save()
            self.assertEqual(json.loads(path.read_bytes()), data)

    def test_browse_legacy_when_default_is_corrupt(self):
        self._check_backup_picker("{")

    def test_browse_legacy_when_default_is_empty(self):
        self._check_backup_picker("{}")

    def _check_backup_picker(self, content):
        panel = self.w.models
        panel.path.parent.mkdir(parents=True, exist_ok=True)
        panel.path.write_text(content)
        backup = self.folder / "backup.json"
        data = {"size": [600, 400], "grid": {"columns": 6, "rows": 4},
                "crop": {"left": 0, "top": 0, "right": 600, "bottom": 400}, "rois": [None, None]}
        backup.write_text(json.dumps({"A": data}))
        with patch("PySide6.QtWidgets.QMessageBox.warning"), \
                patch.object(QFileDialog, "getOpenFileName", return_value=(str(backup), "")), \
                patch("PySide6.QtWidgets.QInputDialog.getItem", return_value=("A", True)), \
                patch.object(panel, "save_data") as save:
            panel.export_legacy()
            save.assert_called_once_with(data)
        self.assertEqual(panel.path.read_text(), content)

    def _library(self, count):
        return {f"Model {i}": {"size": [600 + i, 400], "grid": {"columns": i + 1, "rows": 4},
                "crop": {"left": 0, "top": 0, "right": 600, "bottom": 400}, "rois": [None, None]}
                for i in range(count)}

    def test_import_three_add_one_export_four(self):
        source = self.folder / "models.json"
        target = self.folder / "four.json"
        originals = self._library(3)
        source.write_text(json.dumps(originals))
        panel = self.w.models
        with patch("PySide6.QtWidgets.QMessageBox.warning"), \
                patch.object(QFileDialog, "getOpenFileName", return_value=(str(source), "")):
            panel.load_button.click()
        self.assertEqual(panel.list.count(), 3)
        with patch("PySide6.QtWidgets.QInputDialog.getText", return_value=("추가", True)):
            panel.add_button.click()
        self.assertEqual(panel.list.count(), 4)
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            panel.export_button.click()
        self.assertEqual(json.loads(source.read_bytes()), originals)
        fresh = MainWindow()
        self.addCleanup(fresh.close)
        fresh.models.load_path(target)
        self.assertEqual(fresh.models.list.count(), 4)
        saved = json.loads(target.read_bytes())
        self.assertEqual(saved.pop("추가")["grid"], {"columns": 6, "rows": 4})
        self.assertEqual(saved, originals)

    def test_twenty_models_and_cancelled_replacement(self):
        from PySide6.QtWidgets import QMessageBox
        panel = self.w.models
        many = self.folder / "many.json"
        data = self._library(20)
        many.write_text(json.dumps(data))
        panel.load_path(many)
        self.assertEqual(panel.list.count(), 20)
        out = self.folder / "all.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(out), "")):
            panel.export_all()
        self.assertEqual(json.loads(out.read_bytes()), data)
        panel.remove()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            panel.load_path(many)
            self.assertEqual(panel.list.count(), 19)
            self.assertFalse(self.w.close())
        panel.dirty = False

    def test_duplicate_names_rejected_without_partial_import(self):
        panel = self.w.models
        source = self.folder / "library.json"
        original = self._library(3)
        source.write_text(json.dumps(original))
        panel.load_path(source)
        model = json.dumps(original["Model 0"])
        for bad in ("{\"A\":" + model + ",\"A\":" + model + "}",
                    json.dumps({"ok": original["Model 0"], "broken": {}})):
            source.write_text(bad)
            with patch("PySide6.QtWidgets.QMessageBox.warning") as warn:
                panel.load_path(source)
                warn.assert_called_once()
            self.assertEqual(panel.records, original)

    def test_single_file_cannot_replace_a_library(self):
        from PySide6.QtWidgets import QMessageBox
        panel = self.w.models
        path = self.folder / "models.json"
        original = self._library(3)
        path.write_text(json.dumps(original))
        panel.load_path(path)
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")), \
                patch.object(QMessageBox, "warning"), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            panel.save()
        self.assertEqual(json.loads(path.read_bytes()), original)

    def test_same_named_single_preserves_collection_entry(self):
        panel = self.w.models
        path = self.folder / "collection.json"
        entries = self._library(3)
        path.write_text(json.dumps(entries))
        panel.load_path(path)
        single = self.folder / "Model 0.json"
        modified = self._library(1)["Model 0"]
        modified["grid"]["columns"] = 10
        single.write_text(json.dumps(modified))
        panel.load_path(single)
        self.assertEqual(panel.list.count(), 4)
        self.assertEqual(panel.records["Model 0"], entries["Model 0"])
        self.assertTrue(panel.dirty)

    def test_bad_entry_cannot_corrupt_exported_library(self):
        from PySide6.QtWidgets import QMessageBox
        panel = self.w.models
        path = self.folder / "collection.json"
        path.write_text(json.dumps(self._library(3)))
        before = path.read_bytes()
        panel.load_path(path)
        panel.records["invalid"] = {"grid": {}}
        panel.dirty = True
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                patch.object(QMessageBox, "warning") as warning:
            panel.export_all()
            self.assertEqual(path.read_bytes(), before)
            self.assertTrue(panel.dirty)
            warning.assert_called_once()
