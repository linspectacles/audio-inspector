#!/usr/bin/env python3
"""Optional real-Qt acceptance test for Audio Inspector 0.0.4.

Run on a Fedora desktop with PyQt6 installed, from the directory ABOVE
linspectacles_audio_inspector:
    QT_QPA_PLATFORM=offscreen python3 linspectacles_audio_inspector/qa/qt_acceptance_004.py

No real host audio commands or PCM devices are touched: the actual Qt worker,
QThreadPool, model, filter, selection and export path use deterministic mocks.
This is not a live PipeWire/ALSA/PulseAudio or Hub acceptance test.
"""
from __future__ import annotations
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
# Keep applet preference writes out of the user's real home directory.
_config = tempfile.TemporaryDirectory(prefix='linspectacles-audio-qt-')
os.environ['XDG_CONFIG_HOME'] = _config.name

from PyQt6.QtWidgets import QApplication
from linspectacles_audio_inspector.audio_inspector import applet as mod


def snapshot(records, backend='Fixture'):
    return {'records': records, 'state': 'Collected' if records else 'Empty',
            'source': 'Qt acceptance fixture', 'sources': ['test fixture'],
            'attempted_sources': ['test fixture'], 'failed_sources': [],
            'acquired': 'controlled fixture', 'backend': backend, 'notice': ''}


def record_for(view):
    template = {'_filter_values': [], '_sections': {'IDENTITY': {'Unique Marker': f'{view}-marker'}}}
    values = {
        'cards': dict(card=7, id='A', name='Test ALSA', driver='test', devices=2, _filter_values=['test']),
        'pcm': dict(card=7, device=0, name='Test PCM', direction='Playback', substreams=1, state='RUNNING', _filter_values=['Playback']),
        'midi': dict(client='Test client', type='Sequencer', direction='Output', ports=1, state='Not reported', _filter_values=['Sequencer']),
        'devices': dict(device='Test device', id=42, backend='PipeWire', description='Test', profile='test', state='idle', _filter_values=['PipeWire']),
        'endpoints': dict(name='Test sink', type='Sink', state='running', default='Yes', channels=2, format='S16LE', _filter_values=['Sink']),
        'streams': dict(stream='Test stream', application='test player', direction='Playback', state='running', target='Test sink', _filter_values=['Playback']),
        'links': dict(output_node='stream', output_port='out', input_node='sink', input_port='in', state='active', _filter_values=['active']),
    }
    template.update(values[view])
    return template


def until_idle(app, widget, seconds=6):
    deadline = time.monotonic() + seconds
    while widget._acquisitions and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    assert not widget._acquisitions, 'Qt worker did not complete within test timeout'


def main():
    app = QApplication.instance() or QApplication([])
    mod.collect_cards = lambda: snapshot([record_for('cards')], 'ALSA')
    mod.collect_pcm = lambda: snapshot([record_for('pcm')], 'ALSA')
    mod.collect_midi = lambda: snapshot([record_for('midi')], 'ALSA')
    session = {view: snapshot([record_for(view)], 'PipeWire')
               for view in ('devices', 'endpoints', 'streams', 'links')}
    mod.AudioInspectorTab._session_snapshots = staticmethod(lambda: session)
    widget = mod.create_applet()
    widget.show()
    until_idle(app, widget)
    assert widget._current_view == 'cards' and widget.table.rowCount() == 1
    assert 'cards-marker' in widget.info_text.toPlainText()
    for view in mod._VIEW_ORDER:
        widget.view_combo.setCurrentText(mod._VIEW_SPECS[view]['label'])
        until_idle(app, widget)
        assert widget.table.rowCount() == 1, (view, 'missing worker-delivered record')
        assert f'{view}-marker' in widget.info_text.toPlainText(), (view, 'stale metadata')
        widget.search_entry.setText('text-that-cannot-match')
        app.processEvents()
        assert widget.table.rowCount() == 0 and f'{view}-marker' not in widget.info_text.toPlainText()
        widget.search_entry.clear()
        app.processEvents()
        assert widget.table.rowCount() == 1 and f'{view}-marker' in widget.info_text.toPlainText()
    # Prove export includes collection provenance without optional Metadata Details.
    captured = []
    mod.export_records_dialog = lambda _owner, _name, rows, **_kw: captured.extend(rows)
    widget.export_selected_views(['cards', 'links'], include_metadata=False)
    assert 'Acquired' in {r['field'] for r in captured}
    assert 'Provider' in {r['field'] for r in captured}
    assert 'Status' in {r['field'] for r in captured}
    # Refresh through the live worker path; the old record must not survive.
    mod.collect_cards = lambda: snapshot([], 'ALSA')
    widget.view_combo.setCurrentText(mod._VIEW_SPECS['cards']['label'])
    until_idle(app, widget)
    widget.load_modules()
    until_idle(app, widget)
    assert widget.table.rowCount() == 0 and 'cards-marker' not in widget.info_text.toPlainText()
    widget.close()
    app.processEvents()
    _config.cleanup()
    print('PASS real-Qt fixture: 7 views, worker delivery, filter/details, refresh, export provenance')


if __name__ == '__main__':
    main()
