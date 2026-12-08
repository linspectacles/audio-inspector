"""0.0.8: sequencer client declaration invalidates ownership before parsing.

The test oracle checks port ownership and provenance, not only the snapshot
status. No GUI or running ALSA server is required.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from test_original_002 import alsa


class SequencerClientOwnership008(unittest.TestCase):
    @staticmethod
    def snapshot(text):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'devices').write_text('', encoding='utf-8')
            (root / 'seq').mkdir()
            (root / 'seq' / 'clients').write_text(text, encoding='utf-8')
            return alsa.collect_midi(root)

    @staticmethod
    def sequencers(result):
        return {r['client']: r for r in result['records'] if r['type'] == 'Sequencer'}

    @staticmethod
    def unattributed(result):
        return [r for r in result['records'] if r['type'] == 'Unattributed Ports']

    def assert_unattributed(self, result, *port_numbers):
        unattributed = self.unattributed(result)
        self.assertEqual(len(unattributed), 1)
        text = str(unattributed[0]['_sections']['PORTS'])
        for number in port_numbers:
            self.assertIn(f'Port {number}', text)
        for rec in self.sequencers(result).values():
            owned = str(rec['_sections'].get('PORTS', {}))
            for number in port_numbers:
                self.assertNotIn(f'Port {number}', owned)
        self.assertIn('malformed sequencer client', result['notice'])
        self.assertEqual(result['state'], 'Partial')
        self.assertTrue(any('malformed sequencer client' in str(x) for x in result['failed_sources']))

    def test_two_valid_clients_retained_independently(self):
        snap = self.snapshot('Client 14 : "Good" [Kernel]\n  Port 0 : "One" (RWe-)\n'
                             'Client 16 : "Later" [User]\n  Port 3 : "Three" (RW--)\n')
        clients = self.sequencers(snap)
        self.assertEqual(snap['state'], 'Collected')
        self.assertEqual(clients['14 — Good']['ports'], 1)
        self.assertEqual(clients['16 — Later']['ports'], 1)
        self.assertIn('Port 0', str(clients['14 — Good']['_sections']['PORTS']))
        self.assertNotIn('Port 0', str(clients['16 — Later']['_sections']['PORTS']))
        self.assertIn('Port 3', str(clients['16 — Later']['_sections']['PORTS']))

    def test_malformed_alpha_id_never_inherits_previous_owner(self):
        snap = self.snapshot('Client 14 : "Good" [Kernel]\n  Port 0 : "Owned" (RWe-)\n'
                             'Client BOOM : "Bad" [Kernel]\n  Port 9 : "Orphan" (RWe-)\n')
        self.assertEqual(self.sequencers(snap)['14 — Good']['ports'], 1)
        self.assert_unattributed(snap, 9)

    def test_missing_colon_clears_ownership(self):
        snap = self.snapshot('Client 14 : "Good" [Kernel]\nClient 15 "Broken" [Kernel]\n'
                             '  Port 8 : "Orphan" (RWe-)\n')
        self.assertEqual(self.sequencers(snap)['14 — Good']['ports'], 0)
        self.assert_unattributed(snap, 8)

    def test_malformed_numeric_client_clears_ownership(self):
        snap = self.snapshot('Client 14 : "Good" [Kernel]\nClient 15 : malformed\n'
                             '  Port 9 : "Orphan" (RWe-)\n')
        self.assertEqual(self.sequencers(snap)['14 — Good']['ports'], 0)
        self.assert_unattributed(snap, 9)

    def test_consecutive_malformed_headers_cannot_restore_old_owner(self):
        snap = self.snapshot('Client 14 : "Good" [Kernel]\n'
                             'Client BOOM : "Bad" [Kernel]\n  Port 9 : "Unowned" (RWe-)\n'
                             'Client MISSING-COLON "Bad" [Kernel]\n  Port 10 : "Unowned" (RW--)\n')
        self.assertEqual(self.sequencers(snap)['14 — Good']['ports'], 0)
        self.assert_unattributed(snap, 9, 10)

    def test_valid_client_after_bad_header_establishes_new_owner(self):
        snap = self.snapshot('Client 14 : "Good" [Kernel]\n  Port 0 : "Owned" (RWe-)\n'
                             'Client BOOM : "Bad" [Kernel]\n  Port 9 : "Orphan" (RWe-)\n'
                             'Client 16 : "Later" [User]\n  Port 1 : "Later-owned" (RW--)\n')
        seq = self.sequencers(snap)
        self.assertEqual(seq['14 — Good']['ports'], 1)
        self.assertEqual(seq['16 — Later']['ports'], 1)
        self.assertIn('Port 1', str(seq['16 — Later']['_sections']['PORTS']))
        self.assert_unattributed(snap, 9)

    def test_client_info_summary_is_not_malformed_header(self):
        snap = self.snapshot('Client info\n  cur clients : 1\n'
                             'Client 14 : "Good" [Kernel]\n  Port 0 : "Owned" (RWe-)\n')
        self.assertEqual(snap['state'], 'Collected')
        self.assertEqual(self.sequencers(snap)['14 — Good']['ports'], 1)
        self.assertEqual(self.unattributed(snap), [])
        self.assertNotIn('malformed sequencer client', snap['notice'])

    def test_empty_client_info_summary_is_legitimate_empty(self):
        snap = self.snapshot('Client info\n  cur clients : 0\n')
        self.assertEqual(snap['state'], 'Empty')
        self.assertEqual(snap['records'], [])

    def test_unattributed_port_before_any_client_not_later_adopted(self):
        snap = self.snapshot('  Port 8 : "Orphan" (RWe-)\n'
                             'Client 14 : "Good" [Kernel]\n  Port 0 : "Owned" (RWe-)\n')
        self.assertEqual(self.sequencers(snap)['14 — Good']['ports'], 1)
        self.assertEqual(len(self.unattributed(snap)), 1)
        self.assertIn('Port 8', str(self.unattributed(snap)[0]['_sections']['PORTS']))
        self.assertNotIn('Port 8', str(self.sequencers(snap)['14 — Good']['_sections']['PORTS']))

    def test_non_client_words_do_not_clear_client(self):
        snap = self.snapshot('Client 14 : "Good" [Kernel]\n'
                             'Client info\n  Port 0 : "Still owned" (RWe-)\n')
        self.assertEqual(snap['state'], 'Collected')
        self.assertEqual(self.sequencers(snap)['14 — Good']['ports'], 1)
        self.assertFalse(self.unattributed(snap))

    def test_mismatched_client_name_quotes_are_rejected(self):
        snap = self.snapshot('Client 14 : "Good" [Kernel]\n'
                             'Client 15 : "Bad\' [Kernel]\n  Port 9 : "Orphan" (RWe-)\n')
        self.assertEqual(self.sequencers(snap)['14 — Good']['ports'], 0)
        self.assert_unattributed(snap, 9)

    def test_colon_but_no_id_is_malformed(self):
        snap = self.snapshot('Client 14 : "Good" [Kernel]\n'
                             'Client: "Bad" [Kernel]\n  Port 7 : "Orphan" (RWe-)\n')
        self.assertEqual(self.sequencers(snap)['14 — Good']['ports'], 0)
        self.assert_unattributed(snap, 7)


if __name__ == '__main__':
    unittest.main()
