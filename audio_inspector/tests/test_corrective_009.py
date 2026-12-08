"""Audio Inspector 0.0.9: authoritative empty ALSA card inventory.

A complete /proc/asound/cards no-soundcards marker establishes an empty card
inventory independently of the availability of supplementary procfs files.
Contradictory or unrecognized content must not be misclassified as Empty.
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_original_002 import alsa
import test_reaudit_003 as contract_tests


NO_CARDS = '--- no soundcards ---\n'
CARD = ' 0 [USB ]: USB-Audio - Test device\n    USB interface\n'


class NoSoundcardsCorrectiveTests(unittest.TestCase):
    def _root(self, cards):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'cards').write_text(cards, encoding='utf-8')
        return root

    def _assert_authoritative_empty(self, snap, root):
        cards_path = str(root / 'cards')
        self.assertEqual(snap['state'], 'Empty')
        self.assertEqual(snap['records'], [])
        self.assertEqual(snap['backend'], 'ALSA')
        self.assertEqual(snap['source'], cards_path)
        self.assertEqual(snap['sources'], [cards_path])
        self.assertEqual(snap['attempted_sources'], [cards_path])
        self.assertEqual(snap['failed_sources'], [])
        self.assertIn('no ALSA sound cards', snap['notice'])
        self.assertTrue(snap['acquired'])

    def test_no_soundcards_with_absent_supplementary_files_is_empty(self):
        root = self._root(NO_CARDS)
        self._assert_authoritative_empty(alsa.collect_cards(root), root)

    def test_no_soundcards_with_existing_supplementary_files_is_empty(self):
        root = self._root(NO_CARDS)
        (root / 'modules').write_text('', encoding='utf-8')
        (root / 'pcm').write_text('', encoding='utf-8')
        (root / 'devices').write_text('', encoding='utf-8')
        self._assert_authoritative_empty(alsa.collect_cards(root), root)

    def test_no_soundcards_does_not_consult_supplementary_files(self):
        root = self._root(NO_CARDS)
        original_read = alsa._read
        def only_primary(path):
            if Path(path) != root / 'cards':
                raise AssertionError(f'unnecessary supplementary read: {path}')
            return original_read(path)
        with patch.object(alsa, '_read', side_effect=only_primary) as mocked:
            snap = alsa.collect_cards(root)
        self._assert_authoritative_empty(snap, root)
        self.assertEqual(mocked.call_count, 1)

    def test_whitespace_and_case_are_accepted(self):
        for content in ('  --- no soundcards ---  ', '\n\t--- NO SOUNDCARDS ---\n\n',
                        '\r\n --- No SoundCards --- \r\n', '---    no soundcards    ---\n'):
            with self.subTest(content=repr(content)):
                root = self._root(content)
                self._assert_authoritative_empty(alsa.collect_cards(root), root)

    def test_no_soundcards_marker_with_valid_card_is_not_empty(self):
        root = self._root(NO_CARDS + CARD)
        snap = alsa.collect_cards(root)
        self.assertEqual(snap['state'], 'Partial')
        self.assertEqual(len(snap['records']), 1)
        self.assertEqual(snap['records'][0]['card'], 0)
        self.assertIn('no soundcards', snap['notice'])

    def test_valid_card_then_marker_is_not_empty(self):
        root = self._root(CARD + NO_CARDS)
        snap = alsa.collect_cards(root)
        self.assertEqual(snap['state'], 'Partial')
        self.assertEqual(len(snap['records']), 1)
        self.assertIn('no soundcards', snap['notice'])

    def test_no_soundcards_marker_with_garbage_is_error(self):
        root = self._root(NO_CARDS + 'unrecognized declaration\n')
        snap = alsa.collect_cards(root)
        self.assertEqual(snap['state'], 'Error')
        self.assertEqual(snap['records'], [])
        self.assertIn('Unrecognized', snap['notice'])

    def test_primary_unrecognized_content_is_error(self):
        root = self._root('strange ALSA cards response\n')
        snap = alsa.collect_cards(root)
        self.assertEqual(snap['state'], 'Error')
        self.assertEqual(snap['records'], [])

    def test_primary_missing_remains_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snap = alsa.collect_cards(root)
            self.assertEqual(snap['state'], 'Unavailable')
            self.assertEqual(snap['sources'], [])
            self.assertEqual(snap['attempted_sources'], [str(root / 'cards')])
            self.assertIn(str(root / 'cards'), snap['failed_sources'])

    def test_valid_cards_without_supplementary_remain_partial(self):
        root = self._root(CARD)
        snap = alsa.collect_cards(root)
        self.assertEqual(snap['state'], 'Partial')
        self.assertEqual(len(snap['records']), 1)
        self.assertTrue(snap['failed_sources'])
        self.assertEqual(snap['records'][0]['devices'], 'Not reported')

    def test_worker_to_inventory_preserves_empty_and_zero_counter(self):
        root = self._root(NO_CARDS)
        contract_tests.WorkerToWidgetContract.setUpClass()
        worker = contract_tests.WorkerToWidgetContract.ns['_AcquisitionTask']('cards', lambda: alsa.collect_cards(root))
        worker.run()
        self.assertEqual(len(worker.signals.completed.records), 1)
        key, snapshots = worker.signals.completed.records[0]
        host = contract_tests.WorkerToWidgetContract()._host('cards')
        contract_tests.WorkerToWidgetContract.ns['_acquisition_completed'](host, key, snapshots)
        self.assertEqual(host._datasets['cards'], [])
        self.assertEqual(host._snapshots['cards']['state'], 'Empty')
        self.assertEqual(host.stats_label.value, 'Total cards: 0')
        self.assertIn('Empty', host.status)
        self.assertIn('cards', host._loaded_views)


if __name__ == '__main__':
    unittest.main()
