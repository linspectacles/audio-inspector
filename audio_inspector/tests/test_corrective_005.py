"""Audio Inspector 0.0.5: independent-source audit P1–P5 regressions.

These tests reproduce the defects reported against 0.0.4 rather than merely
checking happy-path fixture data. No Qt or host audio server is required.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_original_002 import alsa, pw, pa, graph


KINDS = ('cards', 'sinks', 'sources', 'sink-inputs', 'source-outputs', 'clients')


def pulse_fixture(**updated):
    data = {kind: [] for kind in KINDS}
    data.update(updated)
    return data


def alsa_card_tree(root):
    (root / 'cards').write_text(' 0 [TEST ]: HDA-Intel - Test Audio\n   Long Test Audio\n')
    (root / 'modules').write_text(' 0 snd_hda_intel\n')
    (root / 'pcm').write_text('00-00: Test PCM : Test PCM : playback 1\n')
    (root / 'devices').write_text('  1:        : sequencer\n  2: [ 0- 0]: digital audio playback\n')


class PulseIdentityValidation(unittest.TestCase):
    def test_empty_card_object_cannot_become_a_card(self):
        snap = pa.parse_pulse(pulse_fixture(cards=[{}]))['devices']
        self.assertEqual(snap['records'], [])
        self.assertEqual(snap['state'], 'Error')
        self.assertIn('cards record 1: missing or invalid index', snap['notice'])
        self.assertIn('pactl --format=json list cards', snap['sources'])
        self.assertIn('cards record 1', '; '.join(snap['failed_sources']))

    def test_empty_sink_object_cannot_become_an_endpoint(self):
        snap = pa.parse_pulse(pulse_fixture(sinks=[{}]))['endpoints']
        self.assertEqual(snap['records'], [])
        self.assertEqual(snap['state'], 'Partial')  # sources query succeeded (empty)
        self.assertIn('sinks record 1', snap['notice'])
        self.assertIn('pactl --format=json list sinks', snap['sources'])

    def test_valid_sinks_are_retained_but_invalid_neighbor_makes_partial(self):
        snap = pa.parse_pulse(pulse_fixture(sinks=[
            {'index': 1, 'name': 'real.sink', 'sample_specification': 's16le 2ch 48000Hz'},
            {},
        ]))['endpoints']
        self.assertEqual(snap['state'], 'Partial')
        self.assertEqual(len(snap['records']), 1)
        self.assertEqual(snap['records'][0]['_sections']['IDENTITY']['Name'], 'real.sink')
        self.assertIn('sinks record 2', snap['notice'])

    def test_source_without_name_or_index_rejected(self):
        snap = pa.parse_pulse(pulse_fixture(sources=[{'index': 2}, {'name': 'ghost'}]))['endpoints']
        self.assertEqual(snap['records'], [])
        self.assertEqual(snap['state'], 'Partial')
        self.assertIn('missing required endpoint/card name', snap['notice'])

    def test_invalid_stream_and_invalid_client_do_not_create_objects(self):
        snap = pa.parse_pulse(pulse_fixture(**{
            'sink-inputs': [{'index': 7, 'client': 5, 'sink': 0}, {}],
            'clients': [{'index': 5, 'properties': {'application.name': 'Real Player'}}, {}],
        }))['streams']
        self.assertEqual(snap['state'], 'Partial')
        self.assertEqual(len(snap['records']), 1)
        self.assertEqual(snap['records'][0]['application'], 'Real Player')
        self.assertIn('sink-inputs record 2', snap['notice'])
        self.assertIn('clients record 2', snap['notice'])

    def test_all_invalid_streams_do_not_claim_an_empty_stream_inventory(self):
        snap = pa.parse_pulse(pulse_fixture(**{'sink-inputs': [{}], 'source-outputs': [{}], 'clients': []}))['streams']
        self.assertEqual(snap['records'], [])
        self.assertEqual(snap['state'], 'Partial')  # independent valid client query
        self.assertNotEqual(snap['state'], 'Empty')

    def test_duplicate_pulse_index_cannot_create_two_devices(self):
        snap = pa.parse_pulse(pulse_fixture(cards=[{'index': 4, 'name': 'one'}, {'index': 4, 'name': 'other'}]))['devices']
        self.assertEqual(snap['state'], 'Partial')
        self.assertEqual(len(snap['records']), 1)
        self.assertIn('duplicate index', snap['notice'])

    def test_valid_zero_index_and_successful_empty_arrays(self):
        data = pulse_fixture(cards=[{'index': 0, 'name': 'card0'}])
        result = pa.parse_pulse(data)
        self.assertEqual(result['devices']['state'], 'Collected')
        self.assertEqual(result['endpoints']['state'], 'Empty')
        self.assertEqual(result['streams']['state'], 'Empty')

    def test_collection_level_status_cannot_hide_record_rejection(self):
        def fake_run(args, **_):
            if args == ['pactl', 'info']:
                return SimpleNamespace(returncode=0, stdout='Server Name: pulseaudio\n', stderr='')
            kind = args[-1]
            body = '[{}]' if kind == 'cards' else '[]'
            return SimpleNamespace(returncode=0, stdout=body, stderr='')
        with patch.object(pa, '_verify_socket', return_value=True), \
             patch.object(pa, '_running_server', return_value=True), \
             patch.object(pa.shutil, 'which', return_value='/usr/bin/pactl'), \
             patch.object(pa.subprocess, 'run', side_effect=fake_run):
            result = pa.collect_pulseaudio()
        self.assertEqual(result['state'], 'Partial')
        self.assertEqual(result['snapshots']['devices']['state'], 'Error')
        self.assertIn('cards record 1', result['notice'])


class ALSASupplementValidation(unittest.TestCase):
    def test_malformed_pcm_supplementary_cannot_create_zero_pcm_count(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); alsa_card_tree(root)
            (root / 'pcm').write_text('unknown malformed PCM inventory entry\n')
            snap = alsa.collect_cards(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertEqual(len(snap['records']), 1)
            self.assertEqual(snap['records'][0]['devices'], 'Not reported')
            self.assertIsNone(snap['records'][0]['pcm_devices'])
            self.assertIn('unrecognized pcm line 1', snap['notice'])
            self.assertTrue(any('pcm:' in failure for failure in snap['failed_sources']))

    def test_valid_pcm_plus_malformed_entry_is_partial_without_false_total(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); alsa_card_tree(root)
            (root / 'pcm').write_text('00-00: Valid : Valid PCM : playback 1\n'
                                      'broken pcm data\n')
            snap = alsa.collect_cards(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertEqual(snap['records'][0]['devices'], 'Not reported')
            self.assertIn('unrecognized pcm line 2', snap['notice'])

    def test_invalid_module_line_is_partial_not_collected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); alsa_card_tree(root)
            (root / 'modules').write_text('unknown module mapping\n')
            snap = alsa.collect_cards(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertEqual(snap['records'][0]['driver'], 'Not reported')
            self.assertIn('unrecognized modules line 1', snap['notice'])

    def test_valid_module_plus_invalid_mapping_keeps_known_driver(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); alsa_card_tree(root)
            (root / 'modules').write_text('0 snd_hda_intel\nundecodable mapping\n')
            snap = alsa.collect_cards(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertEqual(snap['records'][0]['driver'], 'snd_hda_intel')

    def test_malformed_device_mapping_makes_aggregate_unverified(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); alsa_card_tree(root)
            (root / 'devices').write_text('something unexpected instead of devices\n')
            snap = alsa.collect_cards(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertEqual(snap['records'][0]['devices'], 'Not reported')
            self.assertIn('unrecognized devices line 1', snap['notice'])

    def test_valid_supplementary_data_preserves_confirmed_counts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); alsa_card_tree(root)
            snap = alsa.collect_cards(root)
            self.assertEqual(snap['state'], 'Collected')
            self.assertEqual(snap['records'][0]['devices'], 1)
            self.assertEqual(snap['records'][0]['pcm_devices'], 1)


class MIDIPortValidation(unittest.TestCase):
    def _tree(self, root, lines):
        (root / 'seq').mkdir()
        (root / 'devices').write_text('')
        (root / 'seq' / 'clients').write_text(lines)

    def test_malformed_port_not_misreported_as_zero_known_ports(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._tree(root, 'Client 14 : "Midi Through" [Kernel]\n  Port 0 : broken text (RWe-)\n')
            snap = alsa.collect_midi(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertEqual(len(snap['records']), 1)
            client = snap['records'][0]
            self.assertEqual(client['ports'], 'Not established (malformed port data)')
            self.assertEqual(client['_sections']['PORTS']['Successfully Parsed Ports'], 0)
            self.assertIn('malformed sequencer port on line 2', snap['notice'])
            self.assertTrue(any('malformed sequencer port' in x for x in snap['failed_sources']))

    def test_valid_port_survives_malformed_neighbor_but_count_unverified(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._tree(root, 'Client 14 : "Midi Through" [Kernel]\n'
                             '  Port 0 : "Good" (RWe-)\n  Port 1 : broken text (RW--)\n')
            snap = alsa.collect_midi(root)
            self.assertEqual(snap['state'], 'Partial')
            client = snap['records'][0]
            self.assertEqual(client['_sections']['PORTS']['Successfully Parsed Ports'], 1)
            self.assertIn('Port 0: Good', client['_sections']['PORTS']['Reported Capabilities / Subscriptions'])
            self.assertEqual(client['ports'], 'Not established (malformed port data)')

    def test_valid_client_and_ports_remain_collected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._tree(root, 'Client 14 : "Midi Through" [Kernel]\n  Port 0 : "Good" (RWe-)\n')
            snap = alsa.collect_midi(root)
            self.assertEqual(snap['state'], 'Collected')
            self.assertEqual(snap['records'][0]['ports'], 1)

    def test_orphaned_port_declaration_is_not_silently_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._tree(root, 'Port 0 : "Unexpected" (RWe-)\nClient 14 : "Midi Through" [Kernel]\n')
            snap = alsa.collect_midi(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertIn('without a recognized client', snap['notice'])


class PipeWireDuplicateValidation(unittest.TestCase):
    def test_duplicate_node_ids_rejected_instead_of_last_wins(self):
        objs = [{'id': 9, 'type': 'PipeWire:Interface:Node', 'info': {'props': {'media.class': 'Audio/Sink', 'node.name': 'speakerA'}}},
                {'id': 9, 'type': 'PipeWire:Interface:Node', 'info': {'props': {'media.class': 'Audio/Sink', 'node.name': 'speakerB'}}}]
        with self.assertRaisesRegex(ValueError, 'Duplicate PipeWire object ID 9'):
            pw.parse_graph(objs)

    def test_duplicate_ids_across_object_types_rejected(self):
        objs = graph()
        objs[-1]['id'] = objs[0]['id']
        with self.assertRaisesRegex(ValueError, 'Duplicate PipeWire object ID'):
            pw.parse_graph(objs)

    def test_distinct_id_types_are_not_treated_as_distinct_identity(self):
        objs = [{'id': 9, 'type': 'PipeWire:Interface:Node', 'info': {'props': {'media.class': 'Audio/Sink'}}},
                {'id': '9', 'type': 'PipeWire:Interface:Client', 'info': {'props': {}}}]
        with self.assertRaisesRegex(ValueError, 'Duplicate PipeWire object ID'):
            pw.parse_graph(objs)

    def test_real_unique_graph_continues_to_resolve_links(self):
        snaps = pw.parse_graph(graph())
        self.assertEqual(snaps['links']['state'], 'Collected')
        self.assertEqual(len(snaps['links']['records']), 1)
        self.assertEqual(snaps['streams']['records'][0]['target'], 'output.test')


if __name__ == '__main__':
    unittest.main()
