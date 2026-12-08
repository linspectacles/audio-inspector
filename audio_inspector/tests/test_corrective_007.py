"""0.0.7 raw-MIDI native-mapping identity/duplicate regressions.

One raw-MIDI inventory row represents one (card, device) pair. Native mapping
numbers are recorded separately; rejected duplicate source lines remain visible.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from test_original_002 import alsa
from test_corrective_005 import alsa_card_tree


class RawMidiDeviceIdentityTests(unittest.TestCase):
    @staticmethod
    def snapshot(lines):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'devices').write_text(lines, encoding='utf-8')
            return alsa.collect_midi(root)

    @staticmethod
    def midi_records(snapshot):
        return [r for r in snapshot['records'] if r['type'] == 'Raw MIDI']

    def test_one_mapping_creates_one_device(self):
        snap = self.snapshot(' 8: [ 0- 0]: raw midi\n')
        self.assertEqual(snap['state'], 'Collected')
        rows = self.midi_records(snap)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['client'], '0:0')
        self.assertEqual(rows[0]['_sections']['SOURCE']['Native Mapping Identifiers'], '8')
        self.assertEqual(rows[0]['_sections']['SOURCE']['Rejected Duplicate Entries'], 'None')

    def test_identical_mapping_twice_is_one_row_and_partial(self):
        snap = self.snapshot(' 8: [ 0- 0]: raw midi\n 8: [ 0- 0]: raw midi\n')
        self.assertEqual(snap['state'], 'Partial')
        rows = self.midi_records(snap)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['client'], '0:0')
        src = rows[0]['_sections']['SOURCE']
        self.assertEqual(src['Native Mapping Identifiers'], '8')
        self.assertEqual(src['Distinct Native Mappings'].count('raw midi'), 1)
        self.assertIn('Line 2:', src['Rejected Duplicate Entries'])
        self.assertIn('duplicate', snap['notice'].lower())
        self.assertTrue(any('duplicate' in str(e).lower() for e in snap['failed_sources']))

    def test_distinct_devices_create_distinct_rows(self):
        snap = self.snapshot(' 8: [ 0- 0]: raw midi\n 9: [ 0- 1]: raw midi\n')
        self.assertEqual(snap['state'], 'Collected')
        self.assertEqual([r['client'] for r in self.midi_records(snap)], ['0:0', '0:1'])

    def test_distinct_native_mappings_one_device_preserved(self):
        snap = self.snapshot(' 8: [ 0- 0]: raw midi\n 9: [ 0- 0]: raw midi\n')
        self.assertEqual(snap['state'], 'Collected')
        rows = self.midi_records(snap)
        self.assertEqual(len(rows), 1)
        src = rows[0]['_sections']['SOURCE']
        self.assertEqual(src['Native Mapping Identifiers'], '8, 9')
        self.assertIn('8: [ 0- 0]: raw midi', src['Distinct Native Mappings'])
        self.assertIn('9: [ 0- 0]: raw midi', src['Distinct Native Mappings'])

    def test_alsa_cards_total_uses_distinct_raw_midi_device_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            alsa_card_tree(root)  # One PCM device is already present.
            (root / 'devices').write_text(' 2: [ 0- 0]: digital audio playback\n'
                                          ' 8: [ 0- 1]: raw midi\n'
                                          ' 9: [ 0- 1]: raw midi\n', encoding='utf-8')
            cards = alsa.collect_cards(root)
            midi = alsa.collect_midi(root)
        self.assertEqual(cards['state'], 'Collected')
        self.assertEqual(midi['state'], 'Collected')
        self.assertEqual(cards['records'][0]['devices'], 2)  # 1 PCM + 1 MIDI, not 1 + 2.
        self.assertEqual(len(self.midi_records(midi)), 1)
        self.assertIn('8: [ 0- 1]: raw midi',
                      cards['records'][0]['_sections']['DEVICES']['Raw MIDI Interfaces'])
        self.assertIn('9: [ 0- 1]: raw midi',
                      cards['records'][0]['_sections']['DEVICES']['Raw MIDI Interfaces'])

    def test_duplicate_does_not_hide_unrelated_device(self):
        snap = self.snapshot(' 8: [ 0- 0]: raw midi\n 8: [ 0- 0]: raw midi\n'
                             ' 9: [ 1- 3]: raw midi\n')
        self.assertEqual(snap['state'], 'Partial')
        self.assertEqual([r['client'] for r in self.midi_records(snap)], ['0:0', '1:3'])

    def test_invalid_raw_midi_mapping_is_not_placeholder_device(self):
        snap = self.snapshot('raw midi line without an ALSA device identity\n')
        self.assertEqual(self.midi_records(snap), [])
        self.assertNotEqual(snap['state'], 'Empty')
        self.assertIn('unrecognized raw MIDI mapping', snap['notice'])

    def test_conflicting_native_mapping_id_cannot_create_second_device(self):
        snap = self.snapshot(' 8: [ 0- 0]: raw midi\n 8: [ 1- 1]: raw midi\n')
        self.assertEqual(snap['state'], 'Partial')
        self.assertEqual([r['client'] for r in self.midi_records(snap)], ['0:0'])
        self.assertIn('conflicts', snap['notice'])
        self.assertIn('Line 2:', self.midi_records(snap)[0]['_sections']['SOURCE']['Rejected Duplicate Entries'])


if __name__ == '__main__':
    unittest.main()
