"""0.0.10 hardware-dependent ALSA device identity and count regressions.

Count unique (card, device) interfaces, not native mapping entries; preserve
all distinct source mappings and never merge different categories.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from test_original_002 import alsa
from test_corrective_005 import alsa_card_tree


class HardwareDependentIdentityTests(unittest.TestCase):
    def cards(self, device_lines, *, extra_card=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        alsa_card_tree(root)
        if extra_card:
            with (root / 'cards').open('a', encoding='utf-8') as out:
                out.write(' 1 [TEST1]: Dummy - Second Audio\n   Second card long name\n')
            with (root / 'modules').open('a', encoding='utf-8') as out:
                out.write(' 1 snd_dummy\n')
        (root / 'devices').write_text(device_lines, encoding='utf-8')
        return alsa.collect_cards(root)

    def test_one_hardware_dependent_mapping_counts_one(self):
        snap = self.cards(' 5: [ 0- 0]: hardware dependent\n')
        self.assertEqual(snap['state'], 'Collected')
        self.assertEqual(snap['records'][0]['devices'], 2)  # 1 PCM + 1 hwdep

    def test_two_native_mappings_one_hardware_device_counts_once(self):
        snap = self.cards(' 5: [ 0- 0]: hardware dependent\n'
                          ' 6: [ 0- 0]: hardware dependent\n')
        self.assertEqual(snap['state'], 'Collected')
        record = snap['records'][0]
        self.assertEqual(record['devices'], 2)  # not 3
        details = record['_sections']['DEVICES']['Hardware-dependent Interfaces']
        self.assertIn('5: [ 0- 0]: hardware dependent', details)
        self.assertIn('6: [ 0- 0]: hardware dependent', details)
        self.assertEqual(details.count('hardware dependent'), 2)
        self.assertNotIn('duplicate', snap['notice'].lower())

    def test_two_different_hardware_devices_count_separately(self):
        snap = self.cards(' 5: [ 0- 0]: hardware dependent\n'
                          ' 6: [ 0- 1]: hardware dependent\n')
        self.assertEqual(snap['state'], 'Collected')
        self.assertEqual(snap['records'][0]['devices'], 3)

    def test_same_hardware_index_on_distinct_cards_is_not_merged(self):
        snap = self.cards(' 5: [ 0- 0]: hardware dependent\n'
                          ' 6: [ 1- 0]: hardware dependent\n', extra_card=True)
        self.assertEqual(snap['state'], 'Collected')
        by_card = {r['card']: r['devices'] for r in snap['records']}
        self.assertEqual(by_card, {0: 2, 1: 1})

    def test_raw_midi_and_hwdep_same_card_device_remain_distinct(self):
        snap = self.cards(' 5: [ 0- 0]: hardware dependent\n'
                          ' 8: [ 0- 0]: raw midi\n')
        self.assertEqual(snap['state'], 'Collected')
        self.assertEqual(snap['records'][0]['devices'], 3)  # PCM + hwdep + MIDI
        details = snap['records'][0]['_sections']['DEVICES']
        self.assertIn('raw midi', details['Raw MIDI Interfaces'])
        self.assertIn('hardware dependent', details['Hardware-dependent Interfaces'])

    def test_duplicate_native_mapping_id_remains_partial(self):
        snap = self.cards(' 5: [ 0- 0]: hardware dependent\n'
                          ' 5: [ 0- 0]: hardware dependent\n')
        self.assertEqual(snap['state'], 'Partial')
        self.assertEqual(snap['records'][0]['devices'], 'Not reported')
        self.assertIn('duplicate devices identity 5', snap['notice'])

    def test_malformed_mapping_keeps_count_unverified(self):
        snap = self.cards(' 5: [ 0- 0]: hardware dependent\n'
                          ' malformed mapping\n')
        self.assertEqual(snap['state'], 'Partial')
        self.assertEqual(snap['records'][0]['devices'], 'Not reported')
        self.assertIn('unrecognized devices line', snap['notice'])
        self.assertIn('Confirmed decoded entries (incomplete inventory)',
                      snap['records'][0]['_sections']['DEVICES']['Hardware-dependent Interfaces'])

    def test_combined_pcm_midi_and_hwdep_distinct_device_count(self):
        snap = self.cards(' 2: [ 0- 0]: digital audio playback\n'
                          ' 5: [ 0- 0]: hardware dependent\n'
                          ' 6: [ 0- 0]: hardware dependent\n'
                          ' 7: [ 0- 1]: hardware dependent\n'
                          ' 8: [ 0- 1]: raw midi\n'
                          ' 9: [ 0- 1]: raw midi\n'
                          '10: [ 0- 2]: raw midi\n'
                          '11: [ 0- 0]: control\n')
        self.assertEqual(snap['state'], 'Collected')
        self.assertEqual(snap['records'][0]['devices'], 5)  # PCM 1 + hwdep 2 + MIDI 2
        self.assertEqual(snap['records'][0]['pcm_devices'], 1)

    def test_non_pcm_deviceless_card_is_zero_only_when_sources_valid(self):
        snap = self.cards('  1:        : sequencer\n')
        self.assertEqual(snap['state'], 'Collected')
        self.assertEqual(snap['records'][0]['devices'], 1)  # still one PCM


if __name__ == '__main__':
    unittest.main()
