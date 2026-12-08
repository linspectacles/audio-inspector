#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# LinSpectacles - Linux Inspection Suite
# Copyright (C) 2026 brunonlinespace
# GPL-3.0-or-later

APPLET_ID = "linspectacles-audio-inspector"
APPLET_NAME = "Audio Inspector"
APPLET_VERSION = "0.1.1"
APPLET_AUTHOR = "brunonlinespace"
APPLET_EDITOR = "brunonlinespace"
APPLET_PUBLISHER = "brunonlinespace"
APPLET_ORGANIZATION_ID = "linspectacles"
APPLET_ORGANIZATION_URL = "https://github.com/linspectacles/"
APPLET_REPOSITORY = "https://github.com/linspectacles/audio-inspector"

import json
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QSettings, QThreadPool, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QKeySequence, QPixmap, QShortcut, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QTableWidgetItem, QTabWidget,
    QTextEdit, QVBoxLayout, QWidget,
)
from ._support import BaseInspectorTab, export_records_dialog, metadata_font_qss
from .alsa_data import collect_cards, collect_pcm, collect_midi
from .pipewire_data import collect_pipewire
from .pulseaudio_data import collect_pulseaudio

_VIEW_ORDER = ("cards", "pcm", "midi", "devices", "endpoints", "streams", "links")
_VIEW_SPECS = {
    "cards": {"label": "ALSA Cards", "counter": "Total ALSA Cards", "filter_label": "Driver:",
              "filter_all": "All Drivers", "columns": [
                ("card", "Card", 70, "right"), ("id", "ID", 100, "left"),
                ("name", "Name", 230, "left"), ("driver", "Driver", 170, "left"),
                ("devices", "Devices", 90, "right")], "numeric": {"card", "devices"}},
    "pcm": {"label": "PCM Devices", "counter": "Total PCM Devices", "filter_label": "Direction:",
            "filter_all": "All Directions", "columns": [
                ("card", "Card", 70, "right"), ("device", "Device", 75, "right"),
                ("name", "Name", 240, "left"), ("direction", "Direction", 100, "left"),
                ("substreams", "Substreams", 100, "right"), ("state", "State", 140, "left")],
            "numeric": {"card", "device", "substreams"}},
    "midi": {"label": "MIDI & Sequencer", "counter": "Total MIDI Objects", "filter_label": "Type:",
             "filter_all": "All Types", "columns": [
                 ("client", "Client / Device", 200, "left"), ("type", "Type", 110, "left"),
                 ("direction", "Direction", 130, "left"), ("ports", "Ports", 90, "right"),
                 ("state", "State", 160, "left")], "numeric": {"ports"}},
    "devices": {"label": "Audio Devices", "counter": "Total Audio Devices", "filter_label": "Backend:",
                "filter_all": "All Backends", "columns": [
                    ("device", "Device", 240, "left"), ("id", "ID", 85, "right"),
                    ("backend", "Backend", 125, "left"), ("description", "Description", 230, "left"),
                    ("profile", "Profile", 140, "left"), ("state", "State", 110, "left")],
                "numeric": {"id"}},
    "endpoints": {"label": "Sinks & Sources", "counter": "Total Audio Endpoints", "filter_label": "Type:",
                  "filter_all": "All Types", "columns": [
                      ("name", "Name", 250, "left"), ("type", "Type", 110, "left"),
                      ("state", "State", 100, "left"), ("default", "Default", 100, "left"),
                      ("channels", "Channels", 85, "right"), ("format", "Format", 145, "left")],
                  "numeric": {"channels"}},
    "streams": {"label": "Streams", "counter": "Total Audio Streams", "filter_label": "Direction:",
                "filter_all": "All Directions", "columns": [
                    ("stream", "Stream", 210, "left"), ("application", "Application", 175, "left"),
                    ("direction", "Direction", 105, "left"), ("state", "State", 100, "left"),
                    ("target", "Target", 160, "left")], "numeric": set()},
    "links": {"label": "Links", "counter": "Total Audio Links", "filter_label": "State:",
              "filter_all": "All States", "columns": [
                  ("output_node", "Output Node", 180, "left"), ("output_port", "Output Port", 120, "left"),
                  ("input_node", "Input Node", 180, "left"), ("input_port", "Input Port", 120, "left"),
                  ("state", "State", 100, "left")], "numeric": set()},
}


def _natural_number(value, default=-1):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default

def _populate_sources_canvas(canvas, content):
    """Apply the Journal-family Sources treatment without altering source text."""
    source_heading = QTextCharFormat()
    source_heading.setForeground(QColor("#9cdcfe"))
    source_heading.setFontWeight(600)
    source_body = QTextCharFormat()
    source_body.setForeground(QColor("#dcdcdc"))
    source_body.setFontWeight(400)

    canvas.clear()
    cursor = canvas.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    for line in content.splitlines(keepends=True):
        # Keep the existing descriptions and their indentation byte-for-byte.
        # Non-indented section/source headings use the family blue treatment.
        fmt = source_heading if line.strip() and not line[:1].isspace() else source_body
        cursor.insertText(line, fmt)
    cursor.movePosition(QTextCursor.MoveOperation.Start)
    canvas.setTextCursor(cursor)
    canvas.verticalScrollBar().setValue(0)


class AudioInspectorOptionsDialog(QDialog):
    """Established LinSpectacles Options treatment for Audio Inspector."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setWindowTitle("Options — Audio Inspector")
        self.resize(980, 720)

        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs, 1)

        # Appearance
        appearance_page = QWidget()
        appearance_layout = QVBoxLayout(appearance_page)
        appearance_layout.setContentsMargins(12, 12, 12, 12)
        appearance_layout.setSpacing(10)

        heading = QLabel("Record details")
        heading_font = heading.font()
        heading_font.setBold(True)
        heading.setFont(heading_font)
        appearance_layout.addWidget(heading)

        note = QLabel(
            "Choose how the audio inventory and Metadata Details are arranged."
        )
        note.setWordWrap(True)
        appearance_layout.addWidget(note)

        layout_row = QHBoxLayout()
        layout_row.addWidget(QLabel("Record details layout:"))
        self.layout_combo = QComboBox()
        self.layout_combo.addItems(["Horizontal", "Vertical"])
        self.layout_combo.setCurrentText(owner.details_orientation.title())
        self.layout_combo.currentTextChanged.connect(self._layout_changed)
        layout_row.addWidget(self.layout_combo)
        layout_row.addStretch(1)
        appearance_layout.addLayout(layout_row)

        self.show_metadata_panel = QCheckBox("Show Metadata Details panel (F3)")
        self.show_metadata_panel.setChecked(owner.metadata_panel_visible)
        self.show_metadata_panel.toggled.connect(self._metadata_panel_changed)
        appearance_layout.addWidget(self.show_metadata_panel)

        shortcut_note = QLabel(
            "Shortcuts: F3 hides/restores Metadata Details; "
            "Ctrl+L toggles Horizontal/Vertical layout; "
            "Shift+F5 refreshes the active audio inventory; "
            "Ctrl+/ opens Options."
        )
        shortcut_note.setWordWrap(True)
        appearance_layout.addWidget(shortcut_note)
        appearance_layout.addStretch(1)
        tabs.addTab(appearance_page, "Appearance")

        # Sources
        sources_page = QWidget()
        sources_layout = QVBoxLayout(sources_page)
        sources_layout.setContentsMargins(12, 12, 12, 12)
        sources_layout.setSpacing(10)

        sources_heading = QLabel("Data Sources")
        sources_heading_font = sources_heading.font()
        sources_heading_font.setBold(True)
        sources_heading_font.setPointSize(max(sources_heading_font.pointSize(), 11))
        sources_heading.setFont(sources_heading_font)
        sources_layout.addWidget(sources_heading)

        sources_note = QLabel(
            "Linux interfaces used by this read-only audio inspector."
        )
        sources_note.setWordWrap(True)
        sources_layout.addWidget(sources_note)

        sources_text = QTextEdit()
        sources_text.setReadOnly(True)
        sources_text.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        chosen_font = getattr(owner, "_metadata_font", None)
        font_rule = metadata_font_qss(chosen_font) if chosen_font is not None else ""
        if chosen_font is not None:
            sources_text.setFont(chosen_font)
            sources_text.document().setDefaultFont(chosen_font)
            sources_text.setCurrentFont(chosen_font)
        sources_text.setStyleSheet(
            "QTextEdit { background: #151719; color: #dcdcdc; border: 1px solid #333333; "
            f"{font_rule} "
            "}"
        )
        _populate_sources_canvas(sources_text, owner.sources_text())
        sources_layout.addWidget(sources_text, 1)
        tabs.addTab(sources_page, "Sources")

        # Export
        export_page = QWidget()
        export_layout = QVBoxLayout(export_page)
        export_layout.setContentsMargins(12, 12, 12, 12)
        export_layout.setSpacing(10)

        export_heading = QLabel("Export")
        export_heading_font = export_heading.font()
        export_heading_font.setBold(True)
        export_heading.setFont(export_heading_font)
        export_layout.addWidget(export_heading)

        export_note = QLabel(
            "Choose which Audio Inspector views to include in one export. "
            "Export uses data already collected in this session; an unopened view is not scanned in the background."
        )
        export_note.setWordWrap(True)
        export_layout.addWidget(export_note)

        self.export_view_checks = {}
        for key, label in owner.export_view_specs():
            checkbox = QCheckBox(label)
            checkbox.setChecked(True)
            self.export_view_checks[key] = checkbox
            export_layout.addWidget(checkbox)

        self.export_metadata = QCheckBox("Metadata Details")
        self.export_metadata.setChecked(False)
        export_layout.addWidget(self.export_metadata)
        export_layout.addStretch(1)

        export_row = QHBoxLayout()
        export_row.addStretch(1)
        export_button = QPushButton("Export Selected Views...")
        export_button.clicked.connect(self._export_selected)
        export_row.addWidget(export_button)
        export_layout.addLayout(export_row)
        tabs.addTab(export_page, "Export")

        # About
        about_page = QWidget()
        about_layout = QVBoxLayout(about_page)
        about_layout.setContentsMargins(24, 20, 24, 18)
        about_layout.setSpacing(8)

        icon_label = QLabel()
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_label.setFixedSize(112, 112)
        icon_path = Path(__file__).resolve().parent / "icon.png"
        if icon_path.is_file():
            pixmap = QPixmap(str(icon_path))
            if not pixmap.isNull():
                icon_label.setPixmap(
                    pixmap.scaled(
                        112,
                        112,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
        about_layout.addWidget(icon_label, alignment=Qt.AlignmentFlag.AlignHCenter)

        name = QLabel("<h2 style='margin:0'>Audio Inspector</h2>")
        name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        about_layout.addWidget(name)

        version = QLabel(f"Version {APPLET_VERSION}")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        about_layout.addWidget(version)

        slogan = QLabel("<b>Expose. Explore. Explain.</b>")
        slogan.setAlignment(Qt.AlignmentFlag.AlignCenter)
        about_layout.addWidget(slogan)

        description = QLabel(
            "A read-only LinSpectacles applet inspecting ALSA cards, PCM and MIDI interfaces, "
            "PipeWire and native PulseAudio audio endpoints, application streams and graph links, "
            "without changing audio state."
        )
        description.setWordWrap(True)
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        about_layout.addWidget(description)

        details = QLabel(
            "<b>Build:</b> Standalone LinSpectacles applet<br>"
            "<b>Organisation ID:</b> "
            f"<a href='{APPLET_ORGANIZATION_URL}'>{APPLET_ORGANIZATION_ID}</a><br>"
            f"<b>Applet ID:</b> {APPLET_ID}"
        )
        details.setWordWrap(True)
        details.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        details.setOpenExternalLinks(True)
        details.setAlignment(Qt.AlignmentFlag.AlignCenter)
        about_layout.addWidget(details)

        copyright_label = QLabel(
            "Copyright © 2026 "
            "<a href='https://github.com/brunonlinespace'>brunonlinespace</a>"
        )
        copyright_label.setOpenExternalLinks(True)
        copyright_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        about_layout.addWidget(copyright_label)

        license_label = QLabel("Licensed under GNU GPLv3 or later.")
        license_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        about_layout.addWidget(license_label)

        root_dir = Path(__file__).resolve().parent.parent
        readme_url = QUrl.fromLocalFile(str(root_dir / "README.md")).toString()
        license_url = QUrl.fromLocalFile(str(root_dir / "LICENSE")).toString()
        links = QLabel(
            f"<a href='{readme_url}'>README</a> "
            "&nbsp;·&nbsp; "
            f"<a href='{license_url}'>License</a> "
            "&nbsp;·&nbsp; "
            f"<a href='{APPLET_REPOSITORY}'>Repository</a>"
        )
        links.setOpenExternalLinks(True)
        links.setAlignment(Qt.AlignmentFlag.AlignCenter)
        about_layout.addWidget(links)
        about_layout.addStretch(1)
        tabs.addTab(about_page, "About")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _layout_changed(self, text):
        self.owner.set_details_orientation(str(text).strip().lower(), persist=True)

    def _metadata_panel_changed(self, visible):
        self.owner.set_metadata_panel_visible(bool(visible), persist=True)

    def _export_selected(self):
        selected = [
            key for key, checkbox in self.export_view_checks.items()
            if checkbox.isChecked()
        ]
        self.owner.export_selected_views(
            selected,
            include_metadata=self.export_metadata.isChecked(),
            parent=self,
        )


def _normalise_acquisition(key, result):
    """One strict interface between one-view ALSA and multi-view session jobs.

    Prevents the 0.0.2 regression where the asynchronous ALSA worker emitted
    a single snapshot but the GUI expected {view: snapshot}.
    """
    expected = ('devices', 'endpoints', 'streams', 'links') if key == 'session' else (key,)
    if isinstance(result, dict) and 'snapshots' in result:
        result = result.get('snapshots')
    if key != 'session' and isinstance(result, dict) and 'records' in result:
        result = {key: result}
    from datetime import datetime
    stamp = datetime.now().astimezone().isoformat(timespec='seconds')
    if not isinstance(result, dict):
        result = {}
    normalised = {}
    for view in expected:
        snap = result.get(view)
        if not isinstance(snap, dict) or not isinstance(snap.get('records'), list) or \
                not isinstance(snap.get('state'), str):
            normalised[view] = {'records': [], 'state': 'Error',
                                'notice': 'Collector returned an incomplete/invalid snapshot for this view.',
                                'backend': 'Audio collector', 'source': 'Collection contract',
                                'sources': [], 'attempted_sources': [], 'failed_sources': [],
                                'acquired': stamp}
        else:
            normalised[view] = snap
    return normalised


def _count_description(label, snapshot):
    """Only confirm numeric absence after a successful relevant acquisition."""
    if snapshot is None:
        return f'{label}: Not Collected'
    state = snapshot.get('state', 'Error')
    if state == 'Collecting':
        return f'{label}: Collecting...'
    if state in ('Collected', 'Empty'):
        return f'{label}: {len(snapshot.get("records", []))}'
    if state == 'Partial':
        return f'{label}: {len(snapshot.get("records", []))} confirmed (Partial)'
    return f'{label}: {state}'


class _AcquisitionSignals(QObject):
    completed = pyqtSignal(str, object)


class _AcquisitionTask(QRunnable):
    """One explicitly requested acquisition, off the GUI thread; no polling."""

    def __init__(self, key, collector):
        super().__init__()
        self.key = key
        self.collector = collector
        self.signals = _AcquisitionSignals()

    def run(self):
        try:
            result = self.collector()
            snapshots = _normalise_acquisition(self.key, result)
        except Exception as exc:
            expected = ('devices', 'endpoints', 'streams', 'links') if self.key == 'session' else (self.key,)
            from datetime import datetime
            stamp = datetime.now().astimezone().isoformat(timespec='seconds')
            snapshots = {key: {'records': [], 'state': 'Error',
                               'notice': f'{type(exc).__name__}: {exc}',
                               'backend': 'Audio collector', 'source': 'Collector failed',
                               'sources': [], 'attempted_sources': [], 'failed_sources': [],
                               'acquired': stamp} for key in expected}
        self.signals.completed.emit(self.key, snapshots)


class AudioInspectorTab(BaseInspectorTab):
    """One Kernel-Modules-style inspector shell for seven ALSA and userspace-audio views."""

    NUMERIC_COLUMNS = set()
    BYTE_COLUMNS = set()

    def __init__(self, parent=None):
        initial = _VIEW_SPECS["cards"]
        super().__init__(
            initial["counter"],
            initial["columns"],
            [initial["filter_all"]],
            parent,
        )
        self.export_title = APPLET_NAME
        self._settings = QSettings("brunonlinespace", "Audio Inspector")
        self._datasets = {key: [] for key in _VIEW_ORDER}
        self._loaded_views = set()
        self._current_view = "cards"
        self._host_column_callback = None
        try:
            saved = json.loads(str(self._settings.value("hidden_columns", "[]")))
            self._host_hidden_all = {item for item in saved if isinstance(item, str)} if isinstance(saved, list) else set()
        except (TypeError, ValueError):
            self._host_hidden_all = set()
        self._snapshots = {}
        self._acquisitions = {}  # keep runnable/signals alive through queued result delivery

        # Established selector/action position: View -> Refresh List -> Options...
        self.view_label = QLabel("View:")
        self.view_label.setStyleSheet("font-weight: 600;")
        self.view_combo = QComboBox()
        self.view_combo.addItems([_VIEW_SPECS[key]["label"] for key in _VIEW_ORDER])
        self.view_combo.setMinimumWidth(180)
        refresh_index = self.dash_layout.indexOf(self.refresh_btn)
        self.dash_layout.insertWidget(refresh_index, self.view_label)
        self.dash_layout.insertWidget(refresh_index + 1, self.view_combo)
        self.view_combo.currentTextChanged.connect(self._view_changed)

        self.export_btn.setText("Options...")
        try:
            self.export_btn.clicked.disconnect()
        except TypeError:
            pass
        self.export_btn.clicked.connect(self.show_options)
        self.export_btn.setEnabled(True)

        self.details_orientation = "horizontal"
        self._load_details_orientation()

        self.metadata_panel_visible = True
        self._load_metadata_panel_visibility()

        self._shortcuts = []
        self._install_shortcuts()

        self._configure_view("cards", refresh=False)
        self.load_modules()

    def apply_host_settings(self, settings=None, column_visibility_callback=None):
        settings = settings or {}
        # Keep the authoritative Kernel Modules metadata-font behavior, while storing
        # dynamic-view column visibility as prefixed IDs in the Suite setting.
        super().apply_host_settings(
            {"metadata_font": settings.get("metadata_font", ""), "hidden_columns": []},
            None,
        )
        self._host_column_callback = column_visibility_callback if callable(column_visibility_callback) else None
        self._host_hidden_all = {str(item) for item in settings.get("hidden_columns", [])}
        self.column_visibility.set_changed_callback(self._column_visibility_changed)
        self._apply_view_hidden_columns()

    def _view_prefix(self, view=None):
        return str(view or self._current_view)

    def _visibility_columns(self):
        prefix = self._view_prefix()
        return [
            (f"{prefix}:{column_id}", label, width, alignment)
            for column_id, label, width, alignment in self.columns
        ]

    def _apply_view_hidden_columns(self):
        if not hasattr(self, "column_visibility"):
            return
        self.column_visibility.columns = self._visibility_columns()
        prefix = self._view_prefix() + ":"
        current = [item for item in self._host_hidden_all if item.startswith(prefix)]
        self.column_visibility.apply_hidden(current)

    def _column_visibility_changed(self, hidden_current):
        prefix = self._view_prefix() + ":"
        self._host_hidden_all = {item for item in self._host_hidden_all if not item.startswith(prefix)}
        self._host_hidden_all.update(str(item) for item in hidden_current)
        self._settings.setValue("hidden_columns", json.dumps(sorted(self._host_hidden_all)))
        if callable(self._host_column_callback):
            self._host_column_callback(sorted(self._host_hidden_all))

    def _view_key_from_label(self, label):
        for key in _VIEW_ORDER:
            if _VIEW_SPECS[key]["label"] == label:
                return key
        return "cards"

    def _view_changed(self, label):
        key = self._view_key_from_label(label)
        self._configure_view(key, refresh=False)
        if key not in self._loaded_views:
            self.load_modules()
        else:
            self.modules_data = list(self._datasets[key])
            self._populate_filter_choices()
            self.filter_modules()
            snap = self._snapshots.get(key, {})
            self.set_status(f"{snap.get('state', 'Collected')}: {_VIEW_SPECS[key]['label']}. {snap.get('notice', '')}")

    def _configure_view(self, key, *, refresh=False):
        if key not in _VIEW_SPECS:
            key = "cards"
        self._current_view = key
        spec = _VIEW_SPECS[key]
        self.total_label_text = spec["counter"]
        self.stats_label.setText(_count_description(self.total_label_text, self._snapshots.get(key)))
        self.columns = list(spec["columns"])
        self.NUMERIC_COLUMNS = set(spec["numeric"])
        self._sort_reverse = {}

        self.table.setSortingEnabled(False)
        self.table.clearContents()
        self.table.setRowCount(0)
        self.table.setColumnCount(len(self.columns))
        self.table.setHorizontalHeaderLabels([column[1] for column in self.columns])
        for index, (_cid, _label, width, _alignment) in enumerate(self.columns):
            self.table.setColumnWidth(index, width)
        self._apply_view_hidden_columns()

        self.category_label.setText(spec["filter_label"] or "Category:")
        show_filter = bool(spec["filter_label"])
        self.category_label.setVisible(show_filter)
        self.category_dropdown.setVisible(show_filter)
        self.search_entry.setPlaceholderText(f"Search {spec['label'].lower()}...")
        self.clear_info()

        if refresh:
            self.load_modules()

    def _populate_filter_choices(self):
        spec = _VIEW_SPECS[self._current_view]
        if not spec["filter_label"]:
            return
        values = sorted({
            str(value)
            for record in self.modules_data
            for value in record.get("_filter_values", [])
            if str(value).strip()
        }, key=str.lower)
        self.category_dropdown.blockSignals(True)
        self.category_dropdown.clear()
        self.category_dropdown.addItem(spec["filter_all"])
        self.category_dropdown.addItems(values)
        self.category_dropdown.setCurrentIndex(0)
        self.category_dropdown.blockSignals(False)

    @staticmethod
    def _session_snapshots():
        """Discover session provider only when requested; never use an unverified source."""
        pipewire = collect_pipewire()
        if pipewire.get('state') == 'Collected':
            return pipewire['snapshots']
        pulse = collect_pulseaudio()
        if pulse.get('state') in ('Collected', 'Partial') and pulse.get('snapshots'):
            return pulse['snapshots']
        if pulse.get('state') == 'Unsupported':
            state = pipewire.get('state', 'Unavailable')
            note = ('PulseAudio endpoint is not a separate native source. '
                    + pipewire.get('notice', '') + '; ' + pulse.get('notice', ''))
        else:
            states = (pipewire.get('state'), pulse.get('state'))
            state = ('Restricted' if 'Restricted' in states else
                     'Error' if 'Error' in states else 'Unavailable')
            note = ('PipeWire: ' + pipewire.get('notice', '') +
                    ' PulseAudio: ' + pulse.get('notice', '')).strip()
        from datetime import datetime
        stamp = datetime.now().astimezone().isoformat(timespec='seconds')
        return {key: {'records': [], 'state': state, 'notice': note,
                      'backend': 'No verified accessible userspace audio server',
                      'source': 'Read-only backend discovery (commands may not have run)',
                      'sources': [], 'acquired': stamp}
                for key in ('devices', 'endpoints', 'streams', 'links')}

    def load_modules(self, *_):
        """Acquire only on first selection or user refresh; keep GUI responsive."""
        key = self._current_view
        source = key if key in ('cards', 'pcm', 'midi') else 'session'
        if source in self._acquisitions:
            self.set_status(f'Collecting {_VIEW_SPECS[key]["label"]} — prior request still running.')
            return
        affected = (key,) if source != 'session' else ('devices', 'endpoints', 'streams', 'links')
        # Clear previous source results immediately. A failed refresh must never be
        # displayed as new successful data, even if the last snapshot was valid.
        for view in affected:
            self._datasets[view] = []
            self._loaded_views.discard(view)
            self._snapshots[view] = {'records': [], 'state': 'Collecting',
                                     'notice': 'On-demand acquisition in progress.',
                                     'acquired': 'Not yet acquired', 'source': 'Pending',
                                     'sources': [], 'backend': 'ALSA' if source != 'session' else 'Userspace audio'}
        if self._current_view in affected:
            self.modules_data = []
            self.stats_label.setText(_count_description(self.total_label_text, self._snapshots.get(self._current_view)))
            self._populate_filter_choices()
            self.filter_modules()
        collectors = {'cards': collect_cards, 'pcm': collect_pcm, 'midi': collect_midi,
                      'session': self._session_snapshots}
        task = _AcquisitionTask(source, collectors[source])
        self._acquisitions[source] = task
        task.signals.completed.connect(self._acquisition_completed)
        self.set_status(f'Collecting {_VIEW_SPECS[key]["label"]} (read-only; on demand)...')
        QThreadPool.globalInstance().start(task)

    def _acquisition_completed(self, source, snapshots):
        self._acquisitions.pop(source, None)
        snapshots = _normalise_acquisition(source, snapshots)
        for dataset, snap in snapshots.items():
            if dataset not in _VIEW_SPECS or not isinstance(snap, dict):
                continue
            self._datasets[dataset] = list(snap.get('records', []))
            self._snapshots[dataset] = snap
            self._loaded_views.add(dataset)
        key = self._current_view
        if key not in snapshots:
            return  # user switched views while this acquisition was running
        active = self._snapshots[key]
        self.modules_data = list(self._datasets[key])
        self.stats_label.setText(_count_description(self.total_label_text, active))
        self._populate_filter_choices()
        self.filter_modules()
        state = active.get('state', 'Error')
        notice = active.get('notice', '')
        if state in ('Collected', 'Empty'):
            self.set_status(f'{state}: {_VIEW_SPECS[key]["label"]}. {notice}'.strip())
        else:
            self.set_status(f'{state} — {_VIEW_SPECS[key]["label"]}. {notice}'.strip())

    def _reset_details_to_top(self):
        """Authoritative inventory-details convention: every render opens at the top."""
        cursor = self.info_text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.info_text.setTextCursor(cursor)
        self.info_text.verticalScrollBar().setValue(0)

    def _synchronize_details_after_rebuild(self, matches):
        """Make the details pane describe the rebuilt inventory, never stale Qt selection state."""
        self.clear_info()

        signals_were_blocked = self.table.blockSignals(True)
        try:
            self.table.clearSelection()
            if not matches:
                self.table.setCurrentCell(-1, -1)
            else:
                # Do not rely on itemSelectionChanged here. Qt can keep row 0
                # current across two different datasets and therefore emit no
                # useful selection transition. Explicitly establish row 0.
                self.table.setCurrentCell(0, 0)
                self.table.selectRow(0)
        finally:
            self.table.blockSignals(signals_were_blocked)

        if matches:
            # Explicit rendering is the correctness guarantee. Selection signals
            # remain useful for real user clicks, but are never the only route.
            self._render_record_details(matches[0], self._current_view)
        self._reset_details_to_top()

    def filter_modules(self, *_):
        query = self.search_entry.text().strip().lower()
        spec = _VIEW_SPECS[self._current_view]
        selected = self.category_dropdown.currentText() if spec["filter_label"] else ""

        matches = []
        for record in self.modules_data:
            values = record.get("_filter_values", [])
            match_filter = (
                not spec["filter_label"]
                or selected == spec["filter_all"]
                or selected in [str(value) for value in values]
            )
            match_query = not query or any(
                query in str(value).lower()
                for key, value in record.items()
                if not str(key).startswith("_")
            )
            if match_filter and match_query:
                matches.append(record)

        # Block selection signals while replacing the model.  After the rebuild
        # we explicitly select *and render* the first visible record so details
        # cannot remain attached to the previous View/filter/search dataset.
        signals_were_blocked = self.table.blockSignals(True)
        try:
            self.clear_info()
            self.table.clearSelection()
            self.table.setSortingEnabled(False)
            self.table.setRowCount(len(matches))
            for row, record in enumerate(matches):
                for column_index, (column_id, _label, _width, alignment) in enumerate(self.columns):
                    value = record.get(column_id, "")
                    display = str(value)
                    item = QTableWidgetItem(display)
                    if column_index == 0:
                        item.setData(Qt.ItemDataRole.UserRole, record)
                    if alignment == "right":
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    else:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                    self.table.setItem(row, column_index, item)

        finally:
            self.table.blockSignals(signals_were_blocked)

        self._synchronize_details_after_rebuild(matches)

        if query or (spec["filter_label"] and selected != spec["filter_all"]):
            self.filter_status_lbl.setText(f"(Showing {len(matches)} of {len(self.modules_data)} items)")
        else:
            self.filter_status_lbl.clear()
        self.export_btn.setEnabled(True)

    def sort_by(self, column_id):
        reverse = self._sort_reverse.get(column_id, False)
        if column_id in self.NUMERIC_COLUMNS:
            def key_func(item):
                value = item.get(column_id, -1)
                return value if isinstance(value, int) else _natural_number(value, -1)
        else:
            key_func = lambda item: str(item.get(column_id, "")).lower()
        try:
            self.modules_data.sort(key=key_func, reverse=reverse)
        except Exception:
            self.modules_data.sort(key=lambda item: str(item.get(column_id, "")).lower(), reverse=reverse)
        self._datasets[self._current_view] = list(self.modules_data)
        self._sort_reverse[column_id] = not reverse
        self.filter_modules()

    def on_module_select(self):
        record = self.current_record()
        if not record:
            return
        self._render_record_details(record, self._current_view)
        self._reset_details_to_top()
        primary = record.get(self.columns[0][0], "selected record")
        self.set_status(f"Inspecting {_VIEW_SPECS[self._current_view]['label']} record [{primary}].")

    def _render_record_details(self, record, view):
        self.clear_info()
        for heading, fields in record.get("_sections", {}).items():
            self.append_info(f"--- {heading} ---\n")
            for key, value in fields.items():
                if isinstance(value, (dict, list, tuple)):
                    value = json.dumps(value, indent=2, ensure_ascii=False, default=str)
                self.append_key_value(key, str(value) if value not in (None, "") else "Not reported")
            self.append_info("\n")
        snap = self._snapshots.get(view, {})
        self.append_info("--- SOURCE ---\n")
        for key, value in (("Provider", snap.get("backend", "Not reported")),
                           ("Interface", snap.get("source", "Not reported")),
                           ("Successfully Read/Executed Sources", snap.get("sources", [])),
                           ("Attempted Sources", snap.get("attempted_sources", snap.get("sources", []))),
                           ("Failed Sources", snap.get("failed_sources", [])),
                           ("State", snap.get("state", "Not collected")),
                           ("Acquired", snap.get("acquired", "Not reported")),
                           ("Source Times", snap.get("source_times", "")),
                           ("Note", snap.get("notice", ""))):
            if value:
                if isinstance(value, (dict, list, tuple)):
                    value = json.dumps(value, indent=2, ensure_ascii=False, default=str)
                self.append_key_value(key, str(value))
        self._reset_details_to_top()

    def sources_text(self):
        explanatory = (
            "Audio Inspector is read-only. Its observations are snapshots, not a continuous monitor.\n\n"
            "ALSA cards, drivers and kernel PCM/MIDI inventory (no desktop session required)\n"
            "  /proc/asound/cards, /proc/asound/modules, /proc/asound/devices\n"
            "  /proc/asound/pcm and /proc/asound/card*/pcm*/info, sub*/info, status, hw_params, sw_params\n"
            "  /proc/asound/seq/clients, seq/queues and card*/midi* when present\n\n"
            "PipeWire userspace audio graph (preferred if already running)\n"
            "  pw-dump: Device, Node, Port, Link and Metadata objects from one JSON graph snapshot\n"
            "  PipeWire object IDs are runtime identifiers and may change after a refresh.\n\n"
            "Native PulseAudio userspace fallback (no server autospawn)\n"
            "  pactl info; pactl --format=json list cards/sinks/sources/clients/sink-inputs/source-outputs\n"
            "  Native PulseAudio does not expose PipeWire graph links.\n"
            "  Commands are sequential, not an atomic snapshot; individual query times are reported.\n\n"
            "Important boundaries and limitations\n"
            "  ALSA cards are not interchangeable with userspace audio endpoints.\n"
            "  Monitor sources are not automatically physical microphones.\n"
            "  The presence of a stream does not prove audible playback or recording.\n"
            "  Only the current process's accessible user audio session is inspected.\n"
            "  All commands and procfs reads are observation-only; no hardware opens, privilege,\n"
            "  audio playback, recording, mutations, polling or background subscriptions.\n"
            "  On-demand reads use a worker to keep the GUI responsive; no hidden scans are scheduled.\n"
            "  A live same-user daemon/socket check reduces activation risk but cannot prove none in all configurations.\n"
            "  Missing service, unsupported backend, access denial, partial data and empty inventories\n"
            "  are represented separately; export uses only previously collected views."
        )
        state_lines = ["", "Collection state (this applet session)"]
        for key in _VIEW_ORDER:
            snap = self._snapshots.get(key)
            if snap is None:
                state_lines.append(f"  {_VIEW_SPECS[key]['label']}: Not Collected")
            else:
                state_lines.append(
                    f"  {_VIEW_SPECS[key]['label']}: {snap.get('state', 'Error')} — "
                    f"{snap.get('backend', '')} — {snap.get('acquired', '')}"
                )
                if snap.get("notice"):
                    state_lines.append(f"    {snap['notice']}")
        return explanatory + "\n" + "\n".join(state_lines)

    def show_options(self):
        dialog = AudioInspectorOptionsDialog(self)
        dialog.exec()

    def _add_shortcut(self, sequence, callback):
        shortcut = QShortcut(QKeySequence(sequence), self)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(callback)
        self._shortcuts.append(shortcut)
        return shortcut

    def _install_shortcuts(self):
        self._add_shortcut("F3", self.toggle_metadata_panel)
        self._add_shortcut("Ctrl+L", self.toggle_details_orientation)
        self._add_shortcut("Shift+F5", self.load_modules)
        self._add_shortcut("Ctrl+/", self.show_options)

    def toggle_details_orientation(self):
        target = "vertical" if self.details_orientation == "horizontal" else "horizontal"
        self.set_details_orientation(target, persist=True)

    def _load_metadata_panel_visibility(self):
        value = self._settings.value("metadata_panel_visible", True)
        if isinstance(value, str):
            visible = value.strip().lower() not in {"0", "false", "no", "off"}
        else:
            visible = bool(value)
        self.set_metadata_panel_visible(visible, persist=False)

    def set_metadata_panel_visible(self, visible, *, persist=True):
        self.metadata_panel_visible = bool(visible)
        details_panel = self.splitter.widget(1)
        if details_panel is not None:
            details_panel.setVisible(self.metadata_panel_visible)
        if self.metadata_panel_visible:
            self.set_details_orientation(self.details_orientation, persist=False)
        if persist:
            self._settings.setValue("metadata_panel_visible", self.metadata_panel_visible)
            self._settings.sync()

    def toggle_metadata_panel(self):
        self.set_metadata_panel_visible(not self.metadata_panel_visible, persist=True)

    def _load_details_orientation(self):
        orientation = str(self._settings.value("details_orientation", "horizontal") or "horizontal").lower()
        if orientation not in {"horizontal", "vertical"}:
            orientation = "horizontal"
        self.set_details_orientation(orientation, persist=False)

    def set_details_orientation(self, orientation, *, persist=True):
        orientation = str(orientation or "horizontal").lower()
        if orientation not in {"horizontal", "vertical"}:
            orientation = "horizontal"
        self.details_orientation = orientation
        details_panel = self.splitter.widget(1)
        details_layout = details_panel.layout() if details_panel is not None else None
        if orientation == "vertical":
            self.splitter.setOrientation(Qt.Orientation.Vertical)
            if details_layout is not None:
                details_layout.setContentsMargins(0, 8, 0, 0)
            self.splitter.setSizes([430, 330])
        else:
            self.splitter.setOrientation(Qt.Orientation.Horizontal)
            if details_layout is not None:
                details_layout.setContentsMargins(8, 0, 0, 0)
            self.splitter.setSizes([480, 700])
        if persist:
            self._settings.setValue("details_orientation", orientation)
            self._settings.sync()

    def export_view_specs(self):
        return [(key, _VIEW_SPECS[key]["label"]) for key in _VIEW_ORDER]

    @staticmethod
    def _append_export_view(flat_records, label, records, columns, metadata_renderer=None):
        for index, record in enumerate(records, 1):
            for key, field_label, *_ in columns:
                flat_records.append({"view": label, "record": str(index),
                                     "field": field_label, "value": record.get(key, "")})
            if callable(metadata_renderer):
                flat_records.append({"view": label, "record": str(index),
                                     "field": "Metadata Details", "value": metadata_renderer(record)})

    def metadata_details_for_export(self, view, record):
        original_info = self.info_text
        temp = QTextEdit()
        self.info_text = temp
        try:
            self._render_record_details(record, view)
            return temp.toPlainText()
        finally:
            self.info_text = original_info

    def export_selected_views(self, selected, *, include_metadata=False, parent=None):
        selected = list(selected or [])
        if not selected:
            QMessageBox.information(parent or self, 'Export', 'Select at least one Audio Inspector view to export.')
            return
        rows = []
        for key in _VIEW_ORDER:
            if key not in selected:
                continue
            spec = _VIEW_SPECS[key]
            snap = self._snapshots.get(key, {})
            collected = key in self._loaded_views
            records = self._datasets[key] if collected else []
            provenance = {
                'Status': snap.get('state', 'Not Collected'),
                'Provider': snap.get('backend', 'Not Collected'),
                'Source': snap.get('source', 'No acquisition requested'),
                'Successfully Read/Executed Sources': snap.get('sources', []),
                'Attempted Sources': snap.get('attempted_sources', snap.get('sources', [])),
                'Failed Sources': snap.get('failed_sources', []),
                'Acquired': snap.get('acquired', 'Not Collected'),
                'Per-query Acquisition Times': snap.get('source_times', {}),
                'Records': (len(records) if snap.get('state') in ('Collected', 'Empty') else
                            f"{len(records)} confirmed (Partial)" if snap.get('state') == 'Partial' else
                            f"Not established ({snap.get('state', 'Not Collected')})"),
                'Limitations': snap.get('notice', '') or 'None reported',
            }
            for field, value in provenance.items():
                rows.append({'view': spec['label'], 'record': '', 'field': field,
                             'value': json.dumps(value, ensure_ascii=False, sort_keys=True) if isinstance(value, (dict, list)) else str(value)})
            renderer = (lambda rec, view=key: self.metadata_details_for_export(view, rec)) if include_metadata else None
            self._append_export_view(rows, spec['label'], records, spec['columns'], renderer)
        path = export_records_dialog(parent or self, APPLET_NAME, rows,
            columns=[('view', 'View'), ('record', 'Record'), ('field', 'Field'), ('value', 'Value')])
        if path is not None:
            self.set_status(f'Exported selected Audio Inspector views to {path}')


def create_applet(parent=None):
    return AudioInspectorTab(parent=parent)


def run_standalone():
    import sys
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication, QMainWindow
    from ._support import STANDALONE_STYLESHEET

    app = QApplication(sys.argv)
    app.setApplicationName(APPLET_NAME)
    app.setOrganizationName(APPLET_ORGANIZATION_ID)
    icon_path = Path(__file__).resolve().parent / "icon.png"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    app.setStyleSheet(STANDALONE_STYLESHEET)

    window = QMainWindow()
    if icon_path.is_file():
        window.setWindowIcon(QIcon(str(icon_path)))
    window.setWindowTitle(f"{APPLET_NAME} {APPLET_VERSION} — LinSpectacles Applet")
    window.resize(1200, 780)
    window.setCentralWidget(create_applet())
    window.show()
    return app.exec()
