"""0.0.6 end-to-end collector contracts and adjacent-case regressions.

These deliberately test record ownership and exact claims, not just state='Partial'.
No PyQt installation or running sound server is required for these tests.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_original_002 import alsa, pw, pa, graph
from test_corrective_005 import alsa_card_tree, pulse_fixture


class MidiOwnershipTests(unittest.TestCase):
    def run_client_file(self, text):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'devices').write_text('', encoding='utf-8')
            (root / 'seq').mkdir()
            (root / 'seq' / 'clients').write_text(text, encoding='utf-8')
            return alsa.collect_midi(root)

    @staticmethod
    def clients(snap):
        return {r['client']: r for r in snap['records'] if r['type'] == 'Sequencer'}

    def test_malformed_client_resets_owner_until_next_valid_client(self):
        result = self.run_client_file(
            'Client 14 : "Good" [Kernel]\n'
            '  Port 0 : "Good port" (RWe-)\n'
            'Client 15 : broken format\n'
            '  Port 9 : "Unattributable" (RWe-)\n'
            'Client 16 : "Later" [User]\n'
            '  Port 3 : "Later port" (RW--)\n')
        self.assertEqual(result['state'], 'Partial')
        clients = self.clients(result)
        self.assertEqual(clients['14 — Good']['ports'], 1)
        self.assertEqual(clients['16 — Later']['ports'], 1)
        good = str(clients['14 — Good']['_sections']['PORTS'])
        later = str(clients['16 — Later']['_sections']['PORTS'])
        self.assertNotIn('Port 9', good)
        self.assertNotIn('Port 9', later)
        unattributed = [r for r in result['records'] if r['type'] == 'Unattributed Ports']
        self.assertEqual(len(unattributed), 1)
        self.assertIn('Port 9', str(unattributed[0]['_sections']['PORTS']))
        self.assertIn('malformed sequencer client', result['notice'])

    def test_multiple_invalid_clients_cannot_inherit_old_ports(self):
        result = self.run_client_file(
            'Client 1 : "One" [User]\n'
            'Client 2 : no quotes\n'
            '  Port 5 : "Wrong" (RWe-)\n'
            'Client 3 : invalid again\n'
            '  Port 6 : "Wrong too" (RW--)\n')
        client = self.clients(result)['1 — One']
        self.assertEqual(client['ports'], 0)
        unattributed = [r for r in result['records'] if r['type'] == 'Unattributed Ports']
        self.assertEqual(len(unattributed), 1)
        text = str(unattributed[0]['_sections']['PORTS'])
        self.assertIn('Port 5', text)
        self.assertIn('Port 6', text)
        self.assertEqual(result['state'], 'Partial')

    def test_unattributed_port_at_start_is_never_given_to_later_client(self):
        result = self.run_client_file(
            '  Port 8 : "Before" (RWe-)\nClient 9 : "After" [User]\n'
            '  Port 1 : "Owned" (RWe-)\n')
        self.assertEqual(self.clients(result)['9 — After']['ports'], 1)
        self.assertIn('Port 8', str([r for r in result['records']
                                     if r['type'] == 'Unattributed Ports'][0]['_sections']))

    def test_empty_sequencer_is_not_a_parser_error(self):
        result = self.run_client_file('Client info\n  cur clients : 0\n')
        self.assertEqual(result['state'], 'Empty')
        self.assertEqual(result['records'], [])

    def test_malformed_port_with_valid_owner_remains_unverified(self):
        result = self.run_client_file('Client 14 : "Good" [Kernel]\n'
                                      '  Port 0 : "Good" (RWe-)\n'
                                      '  Port 1 : broken (RWe-)\n')
        self.assertEqual(result['state'], 'Partial')
        client = self.clients(result)['14 — Good']
        self.assertNotEqual(client['ports'], 1)
        self.assertEqual(client['_sections']['PORTS']['Successfully Parsed Ports'], 1)


class PulseMixedResponseTests(unittest.TestCase):
    def test_list_members_validated_individually(self):
        self.assertEqual(pa._array([{'index': 1, 'name': 'good'}, None, 3]),
                         [{'index': 1, 'name': 'good'}, None, 3])

    def test_valid_sink_retained_when_followed_by_none(self):
        result = pa.parse_pulse(pulse_fixture(sinks=[
            {'index': 1, 'name': 'sink.ok', 'sample_specification': 's16le 2ch 48000Hz'}, None]))
        endpoint = result['endpoints']
        self.assertEqual(endpoint['state'], 'Partial')
        self.assertEqual(len(endpoint['records']), 1)
        self.assertEqual(endpoint['records'][0]['_sections']['IDENTITY']['Name'], 'sink.ok')
        self.assertIn('sinks record 2: not an object', endpoint['notice'])
        self.assertIn('pactl --format=json list sinks', endpoint['sources'])

    def test_bad_first_member_cannot_hide_valid_source(self):
        endpoint = pa.parse_pulse(pulse_fixture(sources=[False, {'index': 2, 'name': 'mic.ok'}]))['endpoints']
        self.assertEqual(endpoint['state'], 'Partial')
        self.assertEqual(len(endpoint['records']), 1)
        self.assertEqual(endpoint['records'][0]['_sections']['IDENTITY']['Name'], 'mic.ok')

    def test_malformed_neighbor_in_clients_does_not_erase_valid_stream(self):
        output = pa.parse_pulse(pulse_fixture(**{
            'clients': [None, {'index': 3, 'properties': {'application.name': 'Player'}}],
            'sink-inputs': [None, {'index': 7, 'client': 3, 'sink': 5}],
            'sinks': [{'index': 5, 'name': 'sink.ok'}]
        }))['streams']
        self.assertEqual(output['state'], 'Partial')
        self.assertEqual(len(output['records']), 1)
        self.assertEqual(output['records'][0]['application'], 'Player')
        self.assertIn('sink-inputs record 1', output['notice'])
        self.assertIn('clients record 1', output['notice'])

    def test_all_invalid_card_records_are_error_not_empty(self):
        snap = pa.parse_pulse(pulse_fixture(cards=[None, {}, 'bad']))['devices']
        self.assertEqual(snap['records'], [])
        self.assertEqual(snap['state'], 'Error')
        self.assertIn('not an object', snap['notice'])

    def test_wholly_invalid_response_container_is_rejected(self):
        with self.assertRaises(ValueError):
            pa.parse_pulse(pulse_fixture(cards={'index': 1, 'name': 'wrong container'}))
        with self.assertRaises(ValueError):
            pa._array({'bogus': 5})

    def test_valid_empty_lists_remain_empty(self):
        snaps = pa.parse_pulse(pulse_fixture())
        self.assertEqual(snaps['devices']['state'], 'Empty')
        self.assertEqual(snaps['endpoints']['state'], 'Empty')
        self.assertEqual(snaps['streams']['state'], 'Empty')

    def test_malformed_array_entry_recorded_in_provenance(self):
        snap = pa.parse_pulse(pulse_fixture(sinks=[{'index': 1, 'name': 's'}, None]))['endpoints']
        self.assertTrue(any('not an object' in f for f in snap['failed_sources']))
        self.assertIn('pactl --format=json list sinks', snap['attempted_sources'])


class ALSAMappingClaims(unittest.TestCase):
    def make_card(self, mapping_text):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            alsa_card_tree(root)
            (root / 'devices').write_text(mapping_text)
            return alsa.collect_cards(root)

    def test_bad_mapping_no_absence_claims(self):
        snap = self.make_card('this row does not describe a device\n')
        self.assertEqual(snap['state'], 'Partial')
        rec = snap['records'][0]
        self.assertEqual(rec['devices'], 'Not reported')
        for field in ('Raw MIDI Interfaces', 'Hardware-dependent Interfaces',
                      'PCM Native Mappings (already counted)', 'Control Mappings (excluded)',
                      'Other Device Mappings (excluded)'):
            self.assertNotEqual(rec['_sections']['DEVICES'][field], 'None reported', field)
            self.assertIn('Not established', rec['_sections']['DEVICES'][field])

    def test_valid_subset_of_invalid_mapping_reported_as_subset(self):
        snap = self.make_card(' 1: [ 0- 1]: raw midi\nbogus mapping\n')
        self.assertEqual(snap['state'], 'Partial')
        rec = snap['records'][0]
        self.assertIn('Confirmed decoded entries (incomplete inventory)',
                      rec['_sections']['DEVICES']['Raw MIDI Interfaces'])
        self.assertIn('raw midi', rec['_sections']['DEVICES']['Raw MIDI Interfaces'])
        self.assertIn('Not established', rec['_sections']['DEVICES']['Hardware-dependent Interfaces'])
        self.assertEqual(rec['devices'], 'Not reported')

    def test_valid_mapping_without_extra_devices_is_confirmed_zero_midi(self):
        snap = self.make_card(' 2: [ 0- 0]: digital audio playback\n')
        self.assertEqual(snap['state'], 'Collected')
        self.assertEqual(snap['records'][0]['_sections']['DEVICES']['Raw MIDI Interfaces'], 'None reported')
        self.assertEqual(snap['records'][0]['devices'], 1)

    def test_missing_mapping_is_unavailable_not_confirmed_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            alsa_card_tree(root)
            (root / 'devices').unlink()
            snap = alsa.collect_cards(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertEqual(snap['records'][0]['_sections']['DEVICES']['Raw MIDI Interfaces'],
                             'Source unavailable')


class NeighboringALSAIdentityCases(unittest.TestCase):
    def make_tree(self):
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        alsa_card_tree(root)
        return tmp, root

    def test_midi_malformed_devices_source_makes_partial(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'devices').write_text('unrecognized ALSA device listing\n')
            (root / 'seq').mkdir()
            (root / 'seq' / 'clients').write_text('Client 14 : "Midi Through" [Kernel]\n'
                                                  '  Port 0 : "Output" (RWe-)\n')
            snap = alsa.collect_midi(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertEqual(len(snap['records']), 1)
            self.assertIn('unrecognized devices line', snap['notice'])

    def test_duplicate_card_identity_is_partial_and_not_double_counted(self):
        tmp, root = self.make_tree()
        with tmp:
            (root / 'cards').write_text('0 [A]: HDA-Intel - A\n long A\n'
                                        '0 [B]: USB-Audio - B\n long B\n')
            snap = alsa.collect_cards(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertEqual(len(snap['records']), 1)
            self.assertIn('duplicate ALSA card index', snap['notice'])

    def test_duplicate_module_mapping_makes_driver_unverified(self):
        tmp, root = self.make_tree()
        with tmp:
            (root / 'modules').write_text('0 snd_one\n0 snd_two\n')
            snap = alsa.collect_cards(root)
            self.assertEqual(snap['state'], 'Partial')
            self.assertEqual(snap['records'][0]['driver'], 'Not reported')
            self.assertIn('duplicate modules identity', snap['notice'])

    def test_duplicate_pcm_mapping_not_counted_twice(self):
        tmp, root = self.make_tree()
        with tmp:
            (root / 'pcm').write_text('00-00: Test PCM : Test PCM : playback 1\n'
                                      '00-00: Test PCM : Test PCM : playback 1\n')
            cards = alsa.collect_cards(root)
            self.assertEqual(cards['state'], 'Partial')
            self.assertEqual(cards['records'][0]['devices'], 'Not reported')
            pcm = alsa.collect_pcm(root)
            self.assertEqual(pcm['state'], 'Partial')
            self.assertEqual(len(pcm['records']), 1)
            self.assertIn('duplicate PCM card/device identity', pcm['notice'])

    def test_duplicate_native_mapping_slot_is_not_complete(self):
        tmp, root = self.make_tree()
        with tmp:
            (root / 'devices').write_text(' 4: [ 0- 0]: raw midi\n'
                                          ' 4: [ 0- 0]: raw midi\n')
            cards = alsa.collect_cards(root)
            self.assertEqual(cards['state'], 'Partial')
            self.assertEqual(cards['records'][0]['devices'], 'Not reported')
            self.assertIn('duplicate devices identity', cards['notice'])

    def test_duplicate_sequencer_id_has_no_stolen_port(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'devices').write_text('')
            (root / 'seq').mkdir()
            (root / 'seq' / 'clients').write_text('Client 14 : "First" [Kernel]\n'
                                                  '  Port 0 : "True first" (RW--)\n'
                                                  'Client 14 : "Second" [User]\n'
                                                  '  Port 9 : "Not first" (RW--)\n')
            snap = alsa.collect_midi(root)
            self.assertEqual(snap['state'], 'Partial')
            client = [r for r in snap['records'] if r['type'] == 'Sequencer'][0]
            self.assertEqual(client['ports'], 1)
            self.assertNotIn('Port 9', str(client['_sections']['PORTS']))
            self.assertIn('Port 9', str([r for r in snap['records']
                                        if r['type'] == 'Unattributed Ports'][0]['_sections']))
            self.assertIn('duplicate sequencer client ID', snap['notice'])


class PipeWireDaemonIdentity(unittest.TestCase):
    def _mock_proc(self, named_processes):
        folder = tempfile.TemporaryDirectory()
        root = Path(folder.name)
        for pid, (comm, executable) in enumerate(named_processes, 100):
            proc = root / str(pid)
            proc.mkdir()
            (proc / 'comm').write_text(comm + '\n')
            exe = proc / 'exe'
            # Symlinks emulate Linux /proc/PID/exe; no running daemon is needed.
            exe.symlink_to('/tmp/' + executable)
        return folder, root

    def test_pipewire_pulse_is_not_pipewire(self):
        folder, root = self._mock_proc([('pipewire-pulse', 'pipewire-pulse')])
        with folder:
            original_path = Path
            with patch.object(pw, 'Path', side_effect=lambda item: root if str(item) == '/proc' else original_path(item)):
                self.assertEqual(pw._daemon_pids('pipewire'), [])
                self.assertEqual(len(pw._daemon_pids('pipewire-pulse')), 1)

    def test_exact_daemon_is_found(self):
        folder, root = self._mock_proc([('pipewire', 'pipewire'), ('pipewire-pulse', 'pipewire-pulse'), ('pulseaudio', 'pulseaudio')])
        with folder:
            original_path = Path
            with patch.object(pw, 'Path', side_effect=lambda item: root if str(item) == '/proc' else original_path(item)):
                self.assertEqual([p.name for p in pw._daemon_pids('pipewire')], ['100'])
                self.assertEqual([p.name for p in pw._daemon_pids('pulseaudio')], ['102'])

    def test_prefix_only_never_corroborrates_daemon(self):
        folder, root = self._mock_proc([('pipewire-extra', 'pipewire-extra')])
        with folder:
            original_path = Path
            with patch.object(pw, 'Path', side_effect=lambda item: root if str(item) == '/proc' else original_path(item)):
                self.assertFalse(pw._running_server('pipewire'))


class PreviousPipeWireGraphGuarantees(unittest.TestCase):
    def test_active_and_errored_links_not_confused(self):
        objects = graph()
        active = pw.parse_graph(objects)['streams']['records'][0]
        self.assertEqual(active['target'], 'output.test')
        next(o for o in objects if o['id'] == 30)['info']['state'] = 'error'
        errored = pw.parse_graph(objects)['streams']['records'][0]
        self.assertEqual(errored['target'], 'Not reported')
        self.assertIn('error', str(errored['_sections']['ROUTING']['Reported Direct Endpoint Links (all states)']))

    def test_duplicate_graph_id_is_rejected(self):
        objects = graph()
        objects.append({'id': objects[0]['id'], 'type': 'PipeWire:Interface:Node',
                        'info': {'props': {'media.class': 'Audio/Sink'}}})
        with self.assertRaisesRegex(ValueError, 'Duplicate PipeWire object ID'):
            pw.parse_graph(objects)

    def test_invalid_link_is_not_empty(self):
        objects = graph()
        objects.append({'id': 998, 'type': 'PipeWire:Interface:Link', 'info': {'state': 'error'}})
        with self.assertRaisesRegex(ValueError, 'missing endpoint identifiers'):
            pw.parse_graph(objects)


if __name__ == '__main__':
    unittest.main()
