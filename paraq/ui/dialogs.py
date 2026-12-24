"""Small dialogs: OCR options, OCR languages, translation model, translated selection."""

from __future__ import annotations

import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import tessdata
from ..config import CORE_LANGS
from ..languages import catalog, language_name
from ..ocr import OcrError, available_languages
from ..translate import MODELS


def _megabytes(size: int) -> str:
    return f"{max(size / 1e6, 0.1):.1f} MB" if size < 10e6 else f"{size / 1e6:.0f} MB"


class OcrDialog(QDialog):
    def __init__(self, available: dict, settings, current_title: str | None, n_pending: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Run OCR")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)

        box = QGroupBox("Languages in the document")
        v1 = QVBoxLayout(box)
        self.available = available
        self.checks: dict[str, QCheckBox] = {}
        self.scroll = QScrollArea()  # a full Tesseract installation has more than 100 languages
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.viewport().setAutoFillBackground(False)
        v1.addWidget(self.scroll)
        self.download_note = QLabel()
        self.download_note.setWordWrap(True)
        v1.addWidget(self.download_note)
        row = QHBoxLayout()
        self.primary = QComboBox()
        self.primary.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        row.addWidget(QLabel("Main language:"))
        row.addWidget(self.primary)
        row.addStretch(1)
        add = QPushButton("Add Languages…")
        add.setAutoDefault(False)
        add.clicked.connect(self._add_languages)
        row.addWidget(add)
        v1.addLayout(row)
        hint = QLabel("Tick only the languages that really occur: fewer languages means faster and more accurate OCR.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        v1.addWidget(hint)
        lay.addWidget(box)
        # A language that is not there yet is only ticked when the user asks for it.
        chosen = [c for c in settings.get("ocr_langs") or CORE_LANGS if c in available]
        self._list_languages(chosen, chosen[0] if chosen else "")

        box2 = QGroupBox("Pages")
        v2 = QVBoxLayout(box2)
        self.auto = QRadioButton("Only pages with no text layer or a damaged one (recommended)")
        self.force = QRadioButton("Re-OCR every page, replacing any existing text layer")
        (self.force if settings.get("ocr_mode") == "force" else self.auto).setChecked(True)
        v2.addWidget(self.auto)
        v2.addWidget(self.force)
        lay.addWidget(box2)

        box4 = QGroupBox("Accuracy")
        v4 = QVBoxLayout(box4)
        self.second_look = QCheckBox("Look again for text OCR skipped (headings in the margin, notes, captions)")
        self.second_look.setChecked(bool(settings.get("ocr_second_look")))
        self.fix_russian = QCheckBox("Correct typical OCR letter mix-ups in Russian text (и/н, л/д…) with a dictionary")
        self.fix_russian.setChecked(bool(settings.get("ocr_fix_russian")))
        from .. import ocrfix

        if not ocrfix.available():
            self.fix_russian.setChecked(False)
            self.fix_russian.setEnabled(False)
            self.fix_russian.setText(self.fix_russian.text() + " (dictionary not installed)")
        v4.addWidget(self.second_look)
        v4.addWidget(self.fix_russian)
        lay.addWidget(box4)

        box3 = QGroupBox("Documents")
        v3 = QVBoxLayout(box3)
        self.this_doc = QRadioButton(f"This document: {current_title}" if current_title else "This document")
        self.all_docs = QRadioButton(f"All documents that need OCR ({n_pending})")
        self.this_doc.setEnabled(current_title is not None)
        self.all_docs.setEnabled(n_pending > 0)
        group = QButtonGroup(self)
        group.addButton(self.this_doc)
        group.addButton(self.all_docs)
        (self.this_doc if current_title is not None else self.all_docs).setChecked(True)
        v3.addWidget(self.this_doc)
        v3.addWidget(self.all_docs)
        lay.addWidget(box3)

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        start = buttons.addButton("Start OCR", QDialogButtonBox.AcceptRole)
        start.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _list_languages(self, ticked: list[str], main: str) -> None:
        """One checkbox per language: the four Paraq is built around, then every other installed one."""
        others = [c for c in self.available if c not in CORE_LANGS and not c.endswith("_vert")]
        codes = list(CORE_LANGS) + sorted(others, key=lambda c: language_name(c).lower())
        panel = QWidget()
        grid = QGridLayout(panel)
        grid.setContentsMargins(0, 0, 0, 0)
        self.checks = {}
        for i, code in enumerate(codes):
            cb = QCheckBox(language_name(code))
            if code not in self.available:
                cb.setText(f"{language_name(code)} (download, {_megabytes(tessdata.download_size([code], tessdata.default_quality()))})")
            cb.setChecked(code in ticked)
            cb.toggled.connect(lambda _on: self._ticks_changed())
            self.checks[code] = cb
            grid.addWidget(cb, i // 2, i % 2)
        self.scroll.setWidget(panel)
        panel.setAutoFillBackground(False)
        rows = min(6, (len(codes) + 1) // 2)
        self.scroll.setFixedHeight(panel.sizeHint().height() * rows // max(1, (len(codes) + 1) // 2) + 4)
        self._ticks_changed(main)

    def _ticks_changed(self, main: str = "") -> None:
        main = main or self.primary.currentData()
        self.primary.clear()
        for code, cb in self.checks.items():
            if cb.isChecked():
                self.primary.addItem(language_name(code), code)
        self.primary.setCurrentIndex(max(0, self.primary.findData(main)))
        missing = self.to_download()
        if missing:
            size = tessdata.download_size(missing, tessdata.default_quality())
            self.download_note.setText(f"Will be downloaded first: {', '.join(map(language_name, missing))} ({_megabytes(size)}).")
        self.download_note.setVisible(bool(missing))
        QTimer.singleShot(0, self.adjustSize)  # once the layout has taken in the new contents

    def _add_languages(self) -> None:
        before = set(self.available)
        dlg = LanguageDialog(self)
        dlg.exec()
        ticked = [c for c, cb in self.checks.items() if cb.isChecked()]
        self.available = available_languages()
        # Tick what was just picked, but not the helper packs that came with it.
        new = [c for c in dlg.added if c in self.available and c not in before]
        self._list_languages(ticked + new, self.primary.currentData() or (new[0] if new else ""))

    def languages(self) -> list[str]:
        langs = [c for c, cb in self.checks.items() if cb.isChecked()]
        main = self.primary.currentData()
        if main in langs:
            langs.remove(main)
            langs.insert(0, main)
        return langs

    def to_download(self) -> list[str]:
        """Ticked languages that are not installed yet."""
        return [c for c, cb in self.checks.items() if cb.isChecked() and c not in self.available]

    def mode(self) -> str:
        return "force" if self.force.isChecked() else "auto"

    def all_documents(self) -> bool:
        return self.all_docs.isChecked()


class LanguageDialog(QDialog):
    """Download, add and remove OCR languages. Works while another job is running."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("OCR languages")
        self.resize(640, 620)
        self.added: list[str] = []  # what the user picked in this window
        self.job = None
        lay = QVBoxLayout(self)
        text = QLabel(
            "Tick the languages you need and download them once; after that they work without internet. "
            "They come from the Tesseract project's official collection."
        )
        text.setWordWrap(True)
        lay.addWidget(text)

        top = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Find a language")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        top.addWidget(self.filter, 1)
        self.quality = QComboBox()
        for key, name in tessdata.QUALITIES.items():
            self.quality.addItem(name, key)
        self.quality.setCurrentIndex(self.quality.findData(tessdata.default_quality()))
        self.quality.currentIndexChanged.connect(lambda _i: self._fill())
        top.addWidget(self.quality)
        lay.addLayout(top)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Language", "Code", "Download", "Version"])
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setStretchLastSection(True)
        self.tree.itemChanged.connect(lambda _item, _col: self._update_buttons())
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        lay.addWidget(self.tree, 1)

        self.progress = QWidget()
        row = QHBoxLayout(self.progress)
        row.setContentsMargins(0, 0, 0, 0)
        self.progress_label = QLabel()
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 1000)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(lambda: self.job and self.job.cancel.set())
        row.addWidget(self.progress_label)
        row.addWidget(self.progress_bar, 1)
        row.addWidget(self.cancel)
        self.progress.hide()
        lay.addWidget(self.progress)

        bottom = QHBoxLayout()
        self.b_file = QPushButton("Add From File…")
        self.b_file.setToolTip("Use a .traineddata file you got elsewhere, such as one trained for an old orthography")
        self.b_file.clicked.connect(self._add_file)
        self.b_remove = QPushButton("Remove")
        self.b_remove.clicked.connect(self._remove)
        self.b_download = QPushButton("Download")
        self.b_download.clicked.connect(self._download)
        self.b_close = QPushButton("Close")
        self.b_close.clicked.connect(self.accept)
        for b in (self.b_file, self.b_remove, self.b_download, self.b_close):
            b.setAutoDefault(False)
        bottom.addWidget(self.b_file)
        bottom.addWidget(self.b_remove)
        bottom.addStretch(1)
        bottom.addWidget(self.b_download)
        bottom.addWidget(self.b_close)
        lay.addLayout(bottom)
        self._fill()
        self.filter.setFocus()

    # ---------------------------------------------------------------- list
    def _fill(self) -> None:
        quality = self.quality.currentData()
        ticked = set(self._ticked())
        installed = available_languages()
        listed = {c: l for c, l in catalog().items() if not c.endswith("_vert") or c in installed}
        groups: dict[str, list[tuple[str, str]]] = {"Installed": [], "Languages": [], "Whole scripts": []}
        for code in set(listed) | set(installed):
            if code in installed:
                group = "Installed"
            else:
                group = "Whole scripts" if listed[code].whole_script else "Languages"
            groups[group].append((language_name(code), code))
        self.tree.blockSignals(True)
        self.tree.clear()
        for title, rows in groups.items():
            head = QTreeWidgetItem(self.tree, [f"{title} ({len(rows)})"])
            head.setFirstColumnSpanned(True)
            head.setFlags(Qt.ItemIsEnabled)
            for name, code in sorted(rows, key=lambda r: r[0].lower()):
                have = tessdata.installed_quality(code)
                version = {"best": "Accurate", "fast": "Fast", "other": "Other"}.get(have, "")
                size = _megabytes(tessdata.download_size([code], quality)) if code in listed and have != quality else ""
                item = QTreeWidgetItem(head, [name, code, size, version])
                item.setData(0, Qt.UserRole, code)
                item.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
                if size:  # not here yet, or here in the other quality
                    item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                    item.setCheckState(0, Qt.Checked if code in ticked else Qt.Unchecked)
            head.setExpanded(title != "Whole scripts")
        self.tree.blockSignals(False)
        for col, width in enumerate((280, 120, 90)):
            self.tree.setColumnWidth(col, width)
        self._apply_filter()
        self._update_buttons()

    def _items(self):
        for g in range(self.tree.topLevelItemCount()):
            head = self.tree.topLevelItem(g)
            for i in range(head.childCount()):
                yield head, head.child(i)

    def _ticked(self) -> list[str]:
        return [
            it.data(0, Qt.UserRole) for _h, it in self._items()
            if it.flags() & Qt.ItemIsUserCheckable and it.checkState(0) == Qt.Checked
        ]

    def _selected(self) -> str:
        items = self.tree.selectedItems()
        return (items[0].data(0, Qt.UserRole) or "") if items else ""

    def _apply_filter(self) -> None:
        words = self.filter.text().lower().split()
        found: dict[int, int] = {}
        for head, it in self._items():
            hit = all(w in it.text(0).lower() or it.text(1).lower().startswith(w) for w in words)
            it.setHidden(not hit)
            g = self.tree.indexOfTopLevelItem(head)
            found[g] = found.get(g, 0) + hit
        for g in range(self.tree.topLevelItemCount()):
            head = self.tree.topLevelItem(g)
            head.setHidden(not found.get(g))
            if words:
                head.setExpanded(True)

    def _update_buttons(self) -> None:
        busy = self.job is not None
        codes = self._ticked()
        if codes:
            size = tessdata.download_size(codes, self.quality.currentData())
            self.b_download.setText(f"Download {len(codes)} ({_megabytes(size)})")
        else:
            self.b_download.setText("Download")
        self.b_download.setEnabled(bool(codes) and not busy)
        self.b_remove.setEnabled(not busy and tessdata.is_removable(self._selected()))
        self.b_file.setEnabled(not busy)
        self.quality.setEnabled(not busy)
        self.tree.setEnabled(not busy)

    # ------------------------------------------------------------- actions
    def _download(self) -> None:
        from .workers import LanguageJob

        codes = self._ticked()
        self.job = LanguageJob(codes, self.quality.currentData(), self)
        self.job.progress.connect(self._show_progress)
        self.job.failed.connect(lambda message: QMessageBox.warning(self, "OCR languages", message))
        self.job.finished.connect(lambda: self._finished(codes))
        self.progress_label.setText("Connecting…")
        self.progress_bar.setValue(0)
        self.progress.show()
        self._update_buttons()
        self.job.start()

    def _show_progress(self, stage: str, done: float, total: float) -> None:
        self.progress_label.setText(f"{stage}: {done / 1e6:.0f} of {total / 1e6:.0f} MB")
        self.progress_bar.setValue(int(1000 * done / max(total, 1)))

    def _finished(self, codes: list[str]) -> None:
        self.job.deleteLater()
        self.job = None
        self.progress.hide()
        self.added += [c for c in codes if c in available_languages() and c not in self.added]
        self._fill()

    def _add_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Add a language file", "", "Tesseract language data (*.traineddata)")
        if not path:
            return
        code = tessdata.code_for_file(path)
        if code in available_languages():
            answer = QMessageBox.question(
                self, "OCR languages", f"{language_name(code)} ({code}) is already installed. Use this file instead?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        try:
            self.added.append(tessdata.install_file(path))
        except OcrError as e:
            QMessageBox.warning(self, "OCR languages", str(e))
        self._fill()

    def _remove(self) -> None:
        code = self._selected()
        answer = QMessageBox.question(
            self, "OCR languages", f"Remove {language_name(code)} from this computer?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            tessdata.remove(code)
        except OcrError as e:
            QMessageBox.warning(self, "OCR languages", str(e))
        self._fill()

    def done(self, result: int) -> None:
        if self.job is not None:  # closing the window cancels the download
            self.job.cancel.set()
            self.job.wait()
        super().done(result)


class ModelDialog(QDialog):
    """Choose (and then download) the offline translation model."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        from ..translate import engine_of, find_ollama, model_dir, model_ready, ollama_has, ollama_running, recommended_model

        self.setWindowTitle("Translation model")
        self.setMinimumWidth(560)
        self.custom_dir = ""
        lay = QVBoxLayout(self)
        text = QLabel(
            "Translation runs entirely on this computer. The model is downloaded once; "
            "after that no internet connection is needed and nothing leaves the computer."
        )
        text.setWordWrap(True)
        lay.addWidget(text)

        running = ollama_running()
        installed_ollama = running or bool(find_ollama())
        recommended = recommended_model()
        current = settings.get("translation_model")
        self.radios: dict[str, QRadioButton] = {}
        groups = {
            "nllb": QGroupBox("Fast: NLLB-200 (translates sentence by sentence)"),
            "ollama": QGroupBox("Smarter: TranslateGemma (reads whole paragraphs; runs in the free Ollama app)"),
        }
        for g in groups.values():
            g.setLayout(QVBoxLayout())
            lay.addWidget(g)
        for key, spec in MODELS.items():
            engine = engine_of(key)
            label = spec["label"]
            if engine == "nllb" and model_ready(model_dir(key)):
                label += "  — installed"
            if engine == "ollama" and running and ollama_has(spec["tag"]):
                label += "  — installed"
            if key == recommended:
                label += "  — recommended here"
            rb = QRadioButton(label)
            rb.setChecked(key == current)
            self.radios[key] = rb
            groups[engine].layout().addWidget(rb)
        if running:
            status = "Ollama is running."
        elif installed_ollama:
            status = "Ollama is installed; Paraq starts it when needed."
        else:
            status = (
                "Ollama is not installed. Get it free from <a href='https://ollama.com/download'>ollama.com/download</a>"
                + (" or run the Paraq installer with -Ai gemma-4b." if os.name == "nt" else ".")
            )
        ol = QLabel(status)
        ol.setOpenExternalLinks(True)
        ol.setWordWrap(True)
        groups["ollama"].layout().addWidget(ol)
        speed = QLabel(
            "TranslateGemma takes roughly a minute per page on an M-series Mac (12B) or a laptop "
            "NVIDIA GPU (4B), and longer on a processor alone. NLLB takes a few seconds per page."
        )
        speed.setWordWrap(True)
        speed.setStyleSheet("color: gray;")
        groups["ollama"].layout().addWidget(speed)
        note = QLabel(
            "Licences: NLLB-200 by Meta, CC BY-NC 4.0 (non-commercial). TranslateGemma by Google, Gemma terms of use."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        lay.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = buttons.addButton("Use This Model", QDialogButtonBox.AcceptRole)
        folder = buttons.addButton("Use an NLLB Folder…", QDialogButtonBox.ActionRole)
        folder.clicked.connect(self._pick_folder)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _pick_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Folder with model.bin and sentencepiece.bpe.model")
        if d:
            self.custom_dir = d
            self.accept()

    def model_key(self) -> str:
        for key, rb in self.radios.items():
            if rb.isChecked():
                return key
        return "nllb-1.3B"


class SnippetDialog(QDialog):
    def __init__(self, source: str, english: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Translation of selection")
        self.resize(640, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Original"))
        src = QPlainTextEdit(source)
        src.setReadOnly(True)
        lay.addWidget(src)
        lay.addWidget(QLabel("English"))
        self.en = QPlainTextEdit(english)
        self.en.setReadOnly(True)
        lay.addWidget(self.en)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        copy = QPushButton("Copy English")
        buttons.addButton(copy, QDialogButtonBox.ActionRole)
        copy.clicked.connect(self._copy)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.setAttribute(Qt.WA_DeleteOnClose)

    def show_report(self) -> None:
        """Reuse the dialog for a plain text report (translation test)."""
        layout = self.layout()
        for i in range(layout.count()):
            w = layout.itemAt(i).widget()
            if isinstance(w, QLabel) or (isinstance(w, QPlainTextEdit) and w is self.en):
                w.hide()
        self.resize(760, 560)

    def _copy(self) -> None:
        from PySide6.QtGui import QGuiApplication

        QGuiApplication.clipboard().setText(self.en.toPlainText())
