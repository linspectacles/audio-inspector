"""Adversarial source-format checks for every independently reproduced 0.0.3 audit defect.

These tests are intentionally separate from prior release tests. They do not
require Qt or an audio server; they do not claim GUI/host acceptance.
"""
from __future__ import annotations

import errno
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_original_002 import alsa, pw, graph


class ALSAReauditCorrections(unittest.TestCase):
    def test_mixed_valid_and_invalid_cards_are_partial_not_collected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'cards').write_text(' 0 [Test ]: HDA-Intel - Card Name\n      Long Name\n'
                                             ' 1 [Broken ]: ?? malformed card line\n')
            for name in ('modules', 'pcm', 'devices'):
                (root / name).write_text('')
            snap = alsa.collect_cards(root)
            self.assertEqual(len(snap['records']), 1)
            self.assertEqual(snap['state'], 'Partial')
            self.assertIn('Unrecognized card entries', snap['notice'])
            self.assertIn('line 3', snap['notice'])
            self.assertTrue(snap['failed_sources'])

    def test_mixed_valid_and_invalid_pcm_are_partial(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'pcm').write_text('00-00: valid : Valid PCM : playback 1\n'
                                      'nonsense invalid PCM record\n')
            (root / 'card0' / 'pcm0p' / 'sub0').mkdir(parents=True)
            snap = alsa.collect_pcm(root)
            self.assertEqual(len(snap['records']), 1)
            self.assertEqual(snap['state'], 'Partial')
            self.assertIn('unrecognized PCM entry on line 2', snap['notice'])

    def test_pcm_malformed_record_with_direction_missing_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'pcm').write_text('00-00: valid : Some PCM : playback 1\n'
                                      '00-01: incomplete : Missing Direction\n')
            (root / 'card0' / 'pcm0p' / 'sub0').mkdir(parents=True)
            snap = alsa.collect_pcm(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertIn('incomplete PCM entry', snap['notice'])

    def test_real_io_error_is_error_not_permission_denied(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'cards').write_text('any content')
            original = Path.read_text
            def failed_read(self, *a, **kw):
                if self == root / 'cards':
                    raise OSError(errno.EIO, 'simulated read I/O failure', str(self))
                return original(self, *a, **kw)
            with patch.object(Path, 'read_text', failed_read):
                result = alsa.collect_cards(root)
            self.assertEqual(result['state'], 'Error')
            self.assertIn('OSError', result['notice'])
            self.assertEqual(result['sources'], [])
            self.assertEqual(result['failed_sources'], [str(root / 'cards')])

    def test_actual_permission_denial_is_restricted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'cards').write_text('any content')
            original = Path.read_text
            def denied(self, *a, **kw):
                if self == root / 'cards':
                    raise PermissionError(errno.EACCES, 'denied', str(self))
                return original(self, *a, **kw)
            with patch.object(Path, 'read_text', denied):
                result = alsa.collect_cards(root)
            self.assertEqual(result['state'], 'Restricted')

    def test_partial_exposed_pcm_substreams_flagged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'pcm').write_text('00-00: valid : Valid PCM : playback 2\n')
            (root / 'card0' / 'pcm0p' / 'sub0').mkdir(parents=True)
            snap = alsa.collect_pcm(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertEqual(snap['records'][0]['_sections']['SUBSTREAMS']['Reported Count'], 2)
            self.assertEqual(snap['records'][0]['_sections']['SUBSTREAMS']['Exposed Substreams'], 1)
            self.assertIn('2 substream(s) reported but 1 exposed', snap['notice'])

    def test_unattributed_seq_queues_are_exposed_without_invented_ownership(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'seq').mkdir()
            (root / 'devices').write_text('')
            (root / 'seq' / 'clients').write_text('Client 14 : "Midi Through" [Kernel]\n')
            (root / 'seq' / 'queues').write_text('Queue 3 owner: 14 active\nQueue 9 unknown owner\n')
            snap = alsa.collect_midi(root)
            self.assertEqual(snap['state'], 'Collected')
            client = next(r for r in snap['records'] if r['type'] == 'Sequencer')
            unknown = next(r for r in snap['records'] if r['type'] == 'Sequencer Queue')
            self.assertIn('Queue 3', client['_sections']['RUNTIME']['Reported Queues for Client'])
            self.assertIn('Queue 9', unknown['_sections']['RUNTIME']['Unattributed Queue Lines'])
            self.assertIn('Not established', unknown['_sections']['RUNTIME']['Attribution'])


class PipeWireReauditCorrections(unittest.TestCase):
    def test_wrong_metadata_store_cannot_override_default(self):
        objects = graph()
        objects.append({'id': 41, 'type': 'PipeWire:Interface:Metadata',
                        'props': {'metadata.name': 'unrelated'},
                        'metadata': [{'subject': 0, 'key': 'default.audio.sink',
                                      'value': {'name': 'other.sink'}}]})
        snap = pw.parse_graph(objects)['endpoints']
        self.assertEqual(snap['state'], 'Collected')
        self.assertEqual(snap['records'][0]['default'], 'Yes')

    def test_conflicting_authoritative_default_not_arbitrarily_selected(self):
        objects = graph()
        objects.append({'id': 42, 'type': 'PipeWire:Interface:Metadata',
                        'props': {'metadata.name': 'default'},
                        'metadata': [{'subject': 0, 'key': 'default.audio.sink',
                                      'value': {'name': 'other.sink'}}]})
        snap = pw.parse_graph(objects)['endpoints']
        self.assertEqual(snap['state'], 'Partial')
        self.assertEqual(snap['records'][0]['default'], 'Not reported')
        self.assertIn('conflicting', snap['notice'])

    def test_erred_and_paused_links_not_connected_stream_targets(self):
        for bad_state in ('error', 'paused', 'unlinked', 'init'):
            with self.subTest(state=bad_state):
                objects = graph()
                next(o for o in objects if o['id'] == 30)['info']['state'] = bad_state
                snaps = pw.parse_graph(objects)
                stream = snaps['streams']['records'][0]
                routing = stream['_sections']['ROUTING']
                self.assertEqual(stream['target'], 'Not reported')
                self.assertEqual(routing['Observed Active Direct Endpoints'], 'None confirmed active')
                self.assertEqual(routing['Reported Direct Endpoint Links (all states)'][0]['State'], bad_state)
                self.assertEqual(snaps['links']['records'][0]['state'], bad_state)
                self.assertEqual(snaps['links']['records'][0]['_sections']['LINK']['Active Connection'],
                                 'No (not in active state)')

    def test_active_direct_link_is_reported_with_qualification(self):
        snaps = pw.parse_graph(graph())
        stream = snaps['streams']['records'][0]
        self.assertEqual(stream['target'], 'output.test')
        self.assertEqual(stream['_sections']['ROUTING']['Target Column Basis'],
                         'Observed active direct graph links')
        self.assertEqual(snaps['links']['records'][0]['_sections']['LINK']['Active Connection'], 'Yes')

    def test_intermediate_processing_node_not_assumed_to_be_destination(self):
        objects = graph()
        # Replace the only direct stream->sink link with two links via a filter.
        objects = [o for o in objects if o['id'] != 30]
        objects.append({'id': 12, 'type': 'PipeWire:Interface:Node',
                        'info': {'props': {'media.class': 'Audio/Filter', 'node.name': 'filter'},
                                 'state': 'running'}})
        objects.extend([{'id': 31, 'type': 'PipeWire:Interface:Link',
                         'info': {'output-node-id': 11, 'input-node-id': 12, 'state': 'active'}},
                        {'id': 32, 'type': 'PipeWire:Interface:Link',
                         'info': {'output-node-id': 12, 'input-node-id': 10, 'state': 'active'}}])
        snap = pw.parse_graph(objects)['streams']['records'][0]
        self.assertEqual(snap['target'], 'Not reported')
        self.assertIn('not proof', snap['_sections']['ROUTING']['Indirect/Intermediate Routing'])
        self.assertEqual(snap['_sections']['ROUTING']['Observed Active Direct Endpoints'], 'None confirmed active')

    def test_invalid_link_without_endpoint_ids_is_not_empty(self):
        objects = graph() + [{'id': 50, 'type': 'PipeWire:Interface:Link', 'info': {'state': 'error'}}]
        with self.assertRaisesRegex(ValueError, 'missing endpoint identifiers'):
            pw.parse_graph(objects)

    def test_invalid_node_props_type_is_not_empty(self):
        with self.assertRaisesRegex(ValueError, 'Malformed PipeWire props'):
            pw.parse_graph([{'id': 2, 'type': 'PipeWire:Interface:Node',
                             'info': {'props': 'invalid', 'state': 'idle'}}])

    def test_metadata_name_from_info_props_also_works(self):
        objects = graph()
        objects[-1].pop('props')
        objects[-1]['info'] = {'props': {'metadata.name': 'default'}}
        self.assertEqual(pw.parse_graph(objects)['endpoints']['records'][0]['default'], 'Yes')


if __name__ == '__main__':
    unittest.main()
