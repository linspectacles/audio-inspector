#!/usr/bin/env python3
"""Optional real-Qt 0.0.6 corrective acceptance, using controlled audio fixtures.

Requires PyQt6. Run with QT_QPA_PLATFORM=offscreen on a Linux GUI host.
Exercises real QThreadPool -> signals -> inventory -> selection/details -> export.
This does NOT certify live audio servers, native chooser rendering, or Hub install.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
_config = tempfile.TemporaryDirectory(prefix='linspectacles-audio-qt-006-')
os.environ['XDG_CONFIG_HOME'] = _config.name
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication
from linspectacles_audio_inspector.audio_inspector import applet as ui
from linspectacles_audio_inspector.audio_inspector import alsa_data, pipewire_data, pulseaudio_data


def idle(app, widget, seconds=8.0):
    deadline = time.monotonic() + seconds
    while widget._acquisitions and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    assert not widget._acquisitions, 'Real Qt worker did not complete'


def select(app, widget, key):
    widget.view_combo.setCurrentText(ui._VIEW_SPECS[key]['label'])
    idle(app, widget)


def find_row(widget, text):
    for row in range(widget.table.rowCount()):
        if text in widget.table.item(row, 0).text():
            return row
    raise AssertionError(f'No inventory record containing {text!r}')


def main():
    with tempfile.TemporaryDirectory(prefix='linspectacles-audio-006-fixtures-') as folder:
        root = Path(folder)
        (root / 'cards').write_text(' 0 [TEST]: HDA-Intel - Test ALSA\n   Test Long Name\n')
        (root / 'modules').write_text('0 snd_test\n')
        (root / 'pcm').write_text('00-00: Test PCM : Test PCM : playback 1\n')
        pcm = root / 'card0' / 'pcm0p' / 'sub0'
        pcm.mkdir(parents=True)
        (root / 'card0' / 'pcm0p' / 'info').write_text('card: 0\n')
        for name in ('info', 'status', 'hw_params', 'sw_params'):
            (pcm / name).write_text('state: RUNNING\n' if name == 'status' else 'format: S16_LE\n')
        (root / 'devices').write_text('2: [ 0- 0]: digital audio playback\n')
        (root / 'seq').mkdir()
        (root / 'seq' / 'clients').write_text(
            'Client 14 : "Good" [Kernel]\n  Port 0 : "Good port" (RW--)\n'
            'Client 15 : malformed\n  Port 9 : "Not attributable" (RW--)\n'
            'Client 16 : "Later" [User]\n  Port 1 : "Later port" (RW--)\n')
        ui.collect_cards = lambda: alsa_data.collect_cards(root)
        ui.collect_pcm = lambda: alsa_data.collect_pcm(root)
        ui.collect_midi = lambda: alsa_data.collect_midi(root)

        # A valid native PulseAudio source survives an invalid list neighbor.
        pulse = pulseaudio_data.parse_pulse({
            'cards': [], 'sinks': [None], 'sources': [{'index': 2, 'name': 'mic.ok'}],
            'sink-inputs': [], 'source-outputs': [], 'clients': []})
        ui.AudioInspectorTab._session_snapshots = staticmethod(lambda: pulse)

        app = QApplication.instance() or QApplication([])
        widget = ui.create_applet()
        widget.show()
        idle(app, widget)
        assert widget._current_view == 'cards'
        assert widget.table.rowCount() == 1
        assert 'Test ALSA' in widget.info_text.toPlainText()

        select(app, widget, 'pcm')
        assert widget.table.rowCount() == 1
        assert 'Test PCM' in widget.info_text.toPlainText()
        select(app, widget, 'midi')
        assert widget.table.rowCount() == 3
        assert 'Partial' in widget.stats_label.text()
        widget.table.selectRow(find_row(widget, '14'))
        app.processEvents()
        good_details = widget.info_text.toPlainText()
        assert 'Good port' in good_details and 'Port 9' not in good_details
        widget.table.selectRow(find_row(widget, 'Unattributed sequencer ports'))
        app.processEvents()
        assert 'Port 9' in widget.info_text.toPlainText()
        assert 'Client: Not established' in widget.info_text.toPlainText()

        select(app, widget, 'endpoints')
        assert widget.table.rowCount() == 1
        assert 'Partial' in widget.stats_label.text()
        assert 'mic.ok' in widget.info_text.toPlainText()
        widget.search_entry.setText('no-such-audio-endpoint')
        app.processEvents()
        assert widget.table.rowCount() == 0
        assert 'mic.ok' not in widget.info_text.toPlainText()
        widget.search_entry.clear()
        app.processEvents()
        assert widget.table.rowCount() == 1
        select(app, widget, 'links')
        assert widget.table.rowCount() == 0 and 'Unsupported' in widget.stats_label.text()

        # Refresh to PipeWire and exercise real session-view worker delivery.
        graph = [
            {'id': 10, 'type': 'PipeWire:Interface:Node',
             'info': {'props': {'media.class': 'Audio/Sink', 'node.name': 'sink.ok'}}},
            {'id': 11, 'type': 'PipeWire:Interface:Node',
             'info': {'props': {'media.class': 'Stream/Output/Audio', 'node.name': 'stream.ok'}}},
            {'id': 30, 'type': 'PipeWire:Interface:Link',
             'info': {'output-node-id': 11, 'input-node-id': 10, 'state': 'active'}},
        ]
        ui.AudioInspectorTab._session_snapshots = staticmethod(lambda: pipewire_data.parse_graph(graph))
        widget.load_modules()
        idle(app, widget)
        assert widget.table.rowCount() == 1
        select(app, widget, 'streams')
        assert widget.table.rowCount() == 1
        assert widget.table.item(0, 4).text() == 'sink.ok'
        select(app, widget, 'links')
        assert widget.table.rowCount() == 1
        assert widget.table.item(0, 4).text() == 'active'

        captured = []
        original = ui.export_records_dialog
        ui.export_records_dialog = lambda _host, _name, records, **kwargs: captured.extend(records)
        try:
            widget.export_selected_views(['midi', 'endpoints', 'streams', 'links'], include_metadata=False)
        finally:
            ui.export_records_dialog = original
        fields = {row['field'] for row in captured}
        for required in ('Provider', 'Status', 'Attempted Sources', 'Failed Sources', 'Acquired', 'Limitations'):
            assert required in fields, required

        widget.close()
        app.processEvents()
    _config.cleanup()
    print('PASS Qt 0.0.6: ALSA/PCM/MIDI, ownership, Pulse mixed data, PipeWire stream/links, selection, export')


if __name__ == '__main__':
    main()
