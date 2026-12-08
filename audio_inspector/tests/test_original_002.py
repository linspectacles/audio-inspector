"""Source-format and failure-mode regression checks for Audio Inspector 0.0.2."""
from __future__ import annotations
import sys, tempfile, json, unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

import importlib.util, types
pkg = types.ModuleType('audio_inspector')
pkg.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules['audio_inspector'] = pkg
def _load(name):
    path = Path(pkg.__path__[0]) / f'{name}.py'
    spec = importlib.util.spec_from_file_location('audio_inspector.'+name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module
alsa, pw, pa = _load('alsa_data'), _load('pipewire_data'), _load('pulseaudio_data')


def graph():
    return [
        {'id':5,'type':'PipeWire:Interface:Device','info':{'props':{'media.class':'Audio/Device','device.description':'USB DAC','device.api':'alsa'},
                'params':{'Profile':[{'index':2}], 'EnumProfile':[{'index':1,'name':'off'},{'index':2,'name':'output:stereo'}],
                          'Route':[{'index':3,'name':'Headphones'}], 'EnumRoute':[{'index':3,'name':'Headphones'}]}}},
        {'id':10,'type':'PipeWire:Interface:Node','info':{'props':{'media.class':'Audio/Sink','node.name':'output.test','audio.channels':2,'device.id':5},'state':'running'}},
        {'id':11,'type':'PipeWire:Interface:Node','info':{'props':{'media.class':'Stream/Output/Audio','node.name':'stream.test','client.id':15},'state':'running'}},
        {'id':15,'type':'PipeWire:Interface:Client','info':{'props':{'application.name':'Player','application.process.id':123}}},
        {'id':20,'type':'PipeWire:Interface:Port','info':{'direction':'out','props':{'port.name':'output_FL','node.id':11}}},
        {'id':21,'type':'PipeWire:Interface:Port','info':{'direction':'in','props':{'port.name':'playback_FL','node.id':10}}},
        {'id':30,'type':'PipeWire:Interface:Link','info':{'output-node-id':11,'output-port-id':20,'input-node-id':10,'input-port-id':21,'state':'active'}},
        {'id':40,'type':'PipeWire:Interface:Metadata','props':{'metadata.name':'default'},
         'metadata':[{'subject':0,'key':'default.audio.sink','type':'Spa:String:JSON','value':{'name':'output.test'}}]},
    ]


class ALSATest(unittest.TestCase):
    def test_cards_separate_types_and_absence(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'cards').write_text(' 0 [USB       ]: USB-Audio - Audio X\n                      USB Audio X\n')
            (root/'pcm').write_text('00-00: USB Audio : USB Audio : playback 1 : capture 1\n')
            (root/'devices').write_text('  2: [ 0- 0]: raw midi\n  3: [ 0- 0]: hardware dependent\n')
            (root/'modules').write_text(' 0 snd_usb_audio\n')
            snap=alsa.collect_cards(root)
            self.assertEqual(snap['state'],'Collected')
            r=snap['records'][0]
            self.assertEqual(r['devices'],3)
            self.assertIn('raw midi',r['_sections']['DEVICES']['Raw MIDI Interfaces'])
            self.assertNotIn('hardware dependent',r['_sections']['DEVICES']['Raw MIDI Interfaces'])
            self.assertIn('hardware dependent',r['_sections']['DEVICES']['Hardware-dependent Interfaces'])
            (root/'devices').unlink()
            snap=alsa.collect_cards(root)
            self.assertEqual(snap['state'],'Partial')
            self.assertEqual(snap['records'][0]['devices'],'Not reported')
            self.assertNotIn('/devices',snap['source'])

    def test_pcm_normalized_and_failed_read(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'pcm').write_text('00-00: USB Audio : USB Audio : playback 1 : capture 1\n')
            sub=root/'card0'/'pcm0p'/'sub0'
            sub.mkdir(parents=True)
            (sub/'status').write_text('state: RUNNING\nhw_ptr: 512\ndelay: 16\n')
            (sub/'hw_params').write_text('access: RW_INTERLEAVED\nformat: S16_LE\nchannels: 2\nrate: 48000 (48000/1)\nbuffer_size: 2048\nperiod_size: 512\n')
            (sub/'sw_params').write_text('avail_min: 512\n')
            capture=root/'card0'/'pcm0c'/'sub0'
            capture.mkdir(parents=True)
            snap=alsa.collect_pcm(root)
            self.assertEqual(snap['state'],'Collected')
            playback=[r for r in snap['records'] if r['direction']=='Playback'][0]
            self.assertEqual(playback['state'],'RUNNING')
            norm=playback['_sections']['PARAMETERS']['Normalized Substream Values']['sub0']
            self.assertEqual(norm['Channels'],'2')
            self.assertEqual(norm['Hardware Pointer'],'512')
            orig_read=alsa._read
            with patch.object(alsa,'_read',side_effect=lambda p: None if str(p).endswith('/sub0/status') else orig_read(p)):
                self.assertEqual(alsa.collect_pcm(root)['state'],'Partial')

    def test_unrecognized_procfs_is_not_empty(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'cards').write_text('unexpected kernel card listing\n')
            (root/'pcm').write_text('unexpected kernel PCM listing\n')
            self.assertEqual(alsa.collect_cards(root)['state'], 'Error')
            self.assertEqual(alsa.collect_pcm(root)['state'], 'Error')

    def test_sequencer_client_double_quotes_and_subscriptions(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'seq').mkdir()
            (root/'devices').write_text('  2: [ 0- 0]: raw midi\n')
            (root/'seq'/'clients').write_text('Client  14 : "Midi Through" [Kernel Legacy]\n'
                                              '  Port   0 : "Midi Through Port-0" (RWe-)\n'
                                              '    Connecting To: 20:0\n')
            snap=alsa.collect_midi(root)
            self.assertEqual(snap['state'],'Collected')
            seq=[r for r in snap['records'] if r['type']=='Sequencer'][0]
            self.assertEqual(seq['ports'],1)
            self.assertEqual(seq['direction'],'Bidirectional')
            self.assertIn('20:0',seq['_sections']['PORTS']['Reported Capabilities / Subscriptions'])
            (root/'seq'/'clients').unlink();(root/'seq').rmdir()
            self.assertEqual(alsa.collect_midi(root)['state'],'Collected')
            (root/'devices').unlink()
            self.assertEqual(alsa.collect_midi(root)['state'],'Unavailable')


class PipeWireTest(unittest.TestCase):
    def test_graph(self):
        snaps=pw.parse_graph(graph())
        self.assertEqual(snaps['endpoints']['records'][0]['default'],'Yes')
        link=snaps['links']['records'][0]
        self.assertEqual(link['_sections']['OUTPUT']['Direction'],'out')
        self.assertEqual(link['_sections']['INPUT']['Direction'],'in')
        stream=snaps['streams']['records'][0]
        self.assertEqual(stream['application'],'Player')
        self.assertEqual(stream['_sections']['ROUTING']['Observed Graph Links (all states)'][0]['Peer Node ID'],'10')
        self.assertEqual(snaps['devices']['records'][0]['profile'],'output:stereo')
        self.assertEqual(snaps['devices']['records'][0]['_sections']['ROUTES']['Selected/Reported Routes'][0]['name'],'Headphones')

    def test_metadata_json_string(self):
        objects=graph();objects[-1]['metadata'][0]['value']='{"name":"output.test"}'
        self.assertEqual(pw.parse_graph(objects)['endpoints']['records'][0]['default'],'Yes')

    def test_socket_ownership_matches_running_daemon(self):
        import socket
        with tempfile.TemporaryDirectory() as temp:
            sockpath=str(Path(temp)/'ready.sock')
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.bind(sockpath)
                sock.listen(1)
                import os
                procname=(Path('/proc')/str(os.getpid())/'comm').read_text().strip()
                self.assertTrue(pw._socket_owned_by_daemon(sockpath, procname))
                self.assertFalse(pw._socket_owned_by_daemon(sockpath, 'definitely-not-running'))

    def test_malformed_and_socket_guards(self):
        with self.assertRaises(ValueError):pw.parse_graph([{'type':'PipeWire:Interface:Node','info':'wrong'}])
        with patch.object(pw.shutil,'which',return_value='/usr/bin/pw-dump'), patch.object(pw,'_endpoint_exists',return_value=True),patch.object(pw,'_running_server',return_value=False),patch.object(pw.subprocess,'run') as run:
            self.assertEqual(pw.collect_pipewire()['state'],'Unavailable')
            run.assert_not_called()


class PulseTest(unittest.TestCase):
    def test_formats_states_and_targets(self):
        data={'cards':[], 'sinks':[{'index':3,'name':'out','sample_specification':'s16le 2ch 48000Hz','state':'RUNNING'}],
              'sources':[], 'clients':[{'index':1,'properties':{'application.name':'Songplayer'}}],
              'sink-inputs':[{'index':2,'client':1,'sink':3,'corked':False}], 'source-outputs':[]}
        result=pa.parse_pulse(data,'Default Sink: out')
        e=result['endpoints']['records'][0]
        self.assertEqual(e['channels'],'2');self.assertEqual(e['format'],'s16le');self.assertEqual(e['default'],'Yes')
        stream=result['streams']['records'][0]
        self.assertEqual(stream['state'],'Not reported')
        self.assertEqual(stream['_sections']['STREAM']['Corked'],'No')
        self.assertIn('out',stream['target'])
        self.assertEqual(result['links']['state'],'Unsupported')
        self.assertEqual(result['endpoints']['sources'],['pactl info','pactl --format=json list sinks','pactl --format=json list sources'])

    def test_view_specific_failure(self):
        res=pa.parse_pulse({'cards':[], 'sinks':[], 'sources':[], 'clients':[], 'sink-inputs':[], 'source-outputs':[]},
                           errors={'sources':'access denied'})
        self.assertEqual(res['devices']['state'],'Empty')
        self.assertEqual(res['endpoints']['state'],'Partial')
        self.assertEqual(res['streams']['state'],'Empty')
        self.assertEqual(res['links']['state'],'Unsupported')
        res=pa.parse_pulse({'cards':[], 'sinks':[], 'sources':[]},errors={'sinks':'permission denied','sources':'permission denied'})
        self.assertEqual(res['endpoints']['state'],'Restricted')

    def test_native_guard_and_successful_query_source_times(self):
        with patch.object(pa.shutil,'which',return_value='/usr/bin/pactl'),patch.object(pa,'_verify_socket',return_value=True),patch.object(pa,'_running_server',return_value=False),patch.object(pa.subprocess,'run') as cmd:
            self.assertEqual(pa.collect_pulseaudio()['state'],'Unavailable');cmd.assert_not_called()
        calls=[]
        def fake_run(args, **kwargs):
            calls.append((args,kwargs['env']))
            if args==['pactl','info']:
                return SimpleNamespace(returncode=0,stdout='Server Name: pulseaudio\nDefault Sink: test\n',stderr='')
            return SimpleNamespace(returncode=0,stdout='[]',stderr='')
        with patch.object(pa.shutil,'which',return_value='/usr/bin/pactl'),patch.object(pa,'_verify_socket',return_value=True),patch.object(pa,'_running_server',return_value=True),patch.object(pa.subprocess,'run',side_effect=fake_run):
            result=pa.collect_pulseaudio()
        self.assertEqual(result['state'],'Collected')
        self.assertEqual(len(calls),7)
        self.assertTrue(all(env['LC_ALL']=='C' and env['PULSE_NOAUTOSPAWN']=='1' for _,env in calls))
        self.assertEqual(len(result['snapshots']['streams']['source_times']),4)


if __name__=='__main__':
    unittest.main(verbosity=2)
