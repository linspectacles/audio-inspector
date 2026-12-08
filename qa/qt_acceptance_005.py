#!/usr/bin/env python3
"""Real-Qt corrective acceptance for Audio Inspector 0.0.5, without host scanning.

From the parent of linspectacles_audio_inspector on Fedora with PyQt6 installed:
    QT_QPA_PLATFORM=offscreen python3 linspectacles_audio_inspector/qa/qt_acceptance_004.py
    QT_QPA_PLATFORM=offscreen python3 linspectacles_audio_inspector/qa/qt_acceptance_005.py

This harness exercises real QRunnable/QThreadPool, QTableWidget, view switching,
status counters, selection/Metadata Details and export provenance with malformed
ALSA/PulseAudio and PipeWire duplicate-ID test inputs. It does NOT certify live
ALSA/PipeWire/PulseAudio sessions or Hub installation.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
_config = tempfile.TemporaryDirectory(prefix='linspectacles-audio-qt-005-')
os.environ['XDG_CONFIG_HOME'] = _config.name
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication
from linspectacles_audio_inspector.audio_inspector import applet as ui
from linspectacles_audio_inspector.audio_inspector import alsa_data, pipewire_data, pulseaudio_data


def idle(app, widget, timeout=8.0):
    deadline = time.monotonic() + timeout
    while widget._acquisitions and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    assert not widget._acquisitions, 'Timed out while awaiting real Qt worker signal'


def select(app, widget, view):
    widget.view_combo.setCurrentText(ui._VIEW_SPECS[view]['label'])
    idle(app, widget)


def main():
    with tempfile.TemporaryDirectory(prefix='linspectacles-audio-fixtures-') as directory:
        root = Path(directory)
        (root / 'cards').write_text(' 0 [Test ]: HDA-Intel - Test Audio\n   Long Test Audio\n')
        (root / 'modules').write_text('0 snd_hda_intel\n')
        # Invalid PCM content must not become a confirmed zero in ALSA Cards.
        (root / 'pcm').write_text('malformed PCM entry\n')
        (root / 'devices').write_text(' 1: [ 0- 0]: digital audio playback\n')
        (root / 'seq').mkdir()
        (root / 'seq' / 'clients').write_text('Client 14 : "Midi Through" [Kernel]\n'
                                             '  Port 0 : broken port (RWe-)\n')
        ui.collect_cards = lambda: alsa_data.collect_cards(root)
        ui.collect_pcm = lambda: alsa_data.collect_pcm(root)
        ui.collect_midi = lambda: alsa_data.collect_midi(root)

        # One invalid sink cannot become a phantom record; source stays valid.
        pulse = pulseaudio_data.parse_pulse({
            'cards': [{}], 'sinks': [{}],
            'sources': [{'index': 3, 'name': 'real.source'}],
            'sink-inputs': [], 'source-outputs': [], 'clients': []})
        ui.AudioInspectorTab._session_snapshots = staticmethod(lambda: pulse)

        app = QApplication.instance() or QApplication([])
        widget = ui.create_applet()
        widget.show()
        idle(app, widget)
        assert widget._current_view == 'cards'
        assert widget.table.rowCount() == 1
        assert 'Partial' in widget.stats_label.text(), widget.stats_label.text()
        assert 'Test Audio' in widget.table.item(0, 2).text()
        assert 'Not reported' in widget.table.item(0, 4).text()
        assert 'Test Audio' in widget.info_text.toPlainText()

        select(app, widget, 'pcm')
        assert widget.table.rowCount() == 0
        assert 'Error' in widget.stats_label.text()
        select(app, widget, 'midi')
        assert widget.table.rowCount() == 1
        assert 'Partial' in widget.stats_label.text()
        assert 'Not established' in widget.table.item(0, 3).text()
        assert 'Midi Through' in widget.info_text.toPlainText()

        select(app, widget, 'devices')
        assert widget.table.rowCount() == 0
        assert 'Error' in widget.stats_label.text(), widget.stats_label.text()
        assert '0' not in widget.stats_label.text().rsplit(':', 1)[-1]
        select(app, widget, 'endpoints')
        assert widget.table.rowCount() == 1  # the valid source, never the ghost sink
        assert 'Partial' in widget.stats_label.text()
        assert 'real.source' in widget.info_text.toPlainText()
        widget.search_entry.setText('never-a-match')
        app.processEvents()
        assert widget.table.rowCount() == 0
        assert 'real.source' not in widget.info_text.toPlainText()
        widget.search_entry.clear()
        app.processEvents()
        assert widget.table.rowCount() == 1
        assert 'real.source' in widget.info_text.toPlainText()

        exported = []
        original_export = ui.export_records_dialog
        ui.export_records_dialog = lambda _owner, _name, rows, **_kwargs: exported.extend(rows)
        try:
            widget.export_selected_views(['cards', 'devices', 'endpoints'], include_metadata=False)
        finally:
            ui.export_records_dialog = original_export
        fields = {entry['field'] for entry in exported}
        assert {'Status', 'Acquired', 'Provider', 'Failed Sources'} <= fields, fields
        assert 'Partial' in {str(entry['value']) for entry in exported if entry['field'] == 'Status'}

        # Duplicate IDs must surface as Error to the actual GUI worker, never
        # disappear into a misleading empty graph, after an explicit refresh.
        invalid = [
            {'id': 9, 'type': 'PipeWire:Interface:Node',
             'info': {'props': {'media.class': 'Audio/Sink', 'node.name': 'one'}}},
            {'id': 9, 'type': 'PipeWire:Interface:Node',
             'info': {'props': {'media.class': 'Audio/Sink', 'node.name': 'two'}}},
        ]
        ui.AudioInspectorTab._session_snapshots = staticmethod(lambda: pipewire_data.parse_graph(invalid))
        widget.load_modules()
        idle(app, widget)
        assert widget.table.rowCount() == 0
        assert 'Error' in widget.stats_label.text()
        assert 'Duplicate PipeWire object ID' in widget._snapshots['endpoints']['notice']
        assert 'real.source' not in widget.info_text.toPlainText()
        widget.close()
        app.processEvents()
    _config.cleanup()
    print('PASS real Qt: ALSA/Pulse malformed partials, Pulse phantom rejection, 7-view error propagation, metadata and export')


if __name__ == '__main__':
    main()
