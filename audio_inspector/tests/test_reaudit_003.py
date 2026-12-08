"""0.0.3 regressions covering the independent audit and worker-to-GUI contract.

Run: python3 -m unittest discover -s audio_inspector/tests -v
These backend tests require no Qt installation; the source-to-widget contract is
exercised with minimal signal/receiver doubles. Real Qt/Hub tests remain necessary.
"""
from __future__ import annotations
import ast
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_original_002 import alsa, pw, pa, graph


class ALSAIndependentAudits(unittest.TestCase):
    def test_no_double_counting_native_pcm_mappings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'cards').write_text(' 0 [USB ]: USB-Audio - USB audio\n   USB audio at usb-port\n')
            (root/'pcm').write_text('00-00: Analog : Analog : playback 1 : capture 1\n')
            (root/'devices').write_text(' 2: [ 0- 0]: digital audio playback\n 3: [ 0- 0]: digital audio capture\n'
                                        ' 4: [ 0]: control\n 5: [ 0- 0]: raw midi\n 6: [ 0- 0]: hardware dependent\n')
            (root/'modules').write_text(' 0 snd_usb_audio\n')
            r = alsa.collect_cards(root)
            self.assertEqual(r['state'], 'Collected')
            self.assertEqual(r['records'][0]['devices'], 3)
            self.assertEqual(len(r['records'][0]['_sections']['DEVICES']['PCM Native Mappings (already counted)'].splitlines()), 2)
            (root/'modules').unlink()
            partial = alsa.collect_cards(root)
            self.assertEqual(partial['state'], 'Partial')
            self.assertEqual(partial['records'][0]['driver'], 'Not reported')
            self.assertNotIn(str(root/'modules'), partial['sources'])
            self.assertIn(str(root/'modules'), partial['failed_sources'])

    def test_unreadable_primary_is_not_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for collect, name in ((alsa.collect_cards, 'cards'), (alsa.collect_pcm, 'pcm')):
                snap = collect(root)
                self.assertEqual(snap['state'], 'Unavailable')
                self.assertEqual(snap['sources'], [])
                self.assertIn(str(root/name), snap['attempted_sources'])
                self.assertIn(str(root/name), snap['failed_sources'])

    def test_pcm_info_and_timestamp_semantics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'pcm').write_text('00-00: Real : Real PCM : playback 1\n')
            path = root/'card0'/'pcm0p'
            (path/'sub0').mkdir(parents=True)
            (path/'info').write_text('card: 0\ndevice: 0\nsubdevices_count: 1\n')
            (path/'sub0'/'info').write_text('subdevice: 0\nname: playback substream\n')
            (path/'sub0'/'status').write_text('state: RUNNING\ntstamp: 14.7\nhw_ptr: 64\n')
            (path/'sub0'/'hw_params').write_text('rate: 48000\n')
            snap=alsa.collect_pcm(root)
            rec=snap['records'][0]
            norm=rec['_sections']['PARAMETERS']['Normalized Substream Values']['sub0']
            self.assertIn('subdevice: 0', norm['Substream Info'])
            self.assertIn('card: 0', norm['PCM Device Info'])
            run=rec['_sections']['RUNTIME']['Per Substream']['sub0']
            self.assertEqual(run['Reported Timestamp (not elapsed)'], '14.7')
            self.assertNotIn('Elapsed', run)
            self.assertIn(str(path/'sub0'/'status'), snap['attempted_sources'])

    def test_midi_invalid_sequencer_not_successfully_empty_and_queues(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'seq').mkdir()
            (root/'devices').write_text(' 2: [ 0]: control\n')
            (root/'seq'/'clients').write_text('completely unexpected sequencer schema\n')
            snap=alsa.collect_midi(root)
            self.assertNotIn(snap['state'], ('Collected','Empty'))
            (root/'seq'/'clients').write_text('Client 14 : "Midi Through" [Kernel]\n  Port 0 : "Out" (RWe-)\n')
            (root/'seq'/'queues').write_text('Queue 3: owner: 14, running: 1\n')
            snap=alsa.collect_midi(root)
            self.assertEqual(snap['state'], 'Collected')
            seq=snap['records'][0]
            self.assertIn('owner: 14', seq['_sections']['RUNTIME']['Reported Queues for Client'])
            self.assertIn(str(root/'seq'/'queues'), snap['sources'])


class PipeWireIndependentAudits(unittest.TestCase):
    def test_explicit_format_precedence_vs_config_properties(self):
        objects=graph()
        node=next(x for x in objects if x.get('id') == 10)
        node['info']['props'].update({'audio.format':'S16LE','audio.channels':1,'audio.rate':44100})
        node['info']['params']={'Format':[{'format':'F32LE','channels':2,'rate':48000}]}
        rec=pw.parse_graph(objects)['endpoints']['records'][0]
        self.assertEqual(rec['format'], 'F32LE')
        self.assertEqual(rec['channels'], '2')
        self.assertEqual(rec['_sections']['AUDIO']['Sample Rate'], '48000')
        self.assertEqual(rec['_sections']['AUDIO']['Displayed Value Sources']['Format'], 'PipeWire Format parameter')
        self.assertEqual(rec['_sections']['AUDIO']['Reported Audio Properties']['audio.rate'],44100)

    def test_monitor_false_and_graph_target(self):
        objects=graph()
        objects.append({'id':60,'type':'PipeWire:Interface:Node',
                        'info':{'props':{'media.class':'Audio/Source','node.name':'mic','node.monitor':'false'},
                                'state':'idle'}})
        snaps=pw.parse_graph(objects)
        mic=next(r for r in snaps['endpoints']['records'] if r['name'] == 'mic')
        self.assertEqual(mic['type'],'Source')
        stream=snaps['streams']['records'][0]
        self.assertIn('output.test',stream['target'])
        self.assertEqual(stream['_sections']['ROUTING']['Target Column Basis'],'Observed active direct graph links')

    def test_active_route_resolved_only_by_reported_index(self):
        obj=graph()[0]
        obj['info']['params']['Route']=[{'index':3,'device':2}]
        obj['info']['params']['EnumRoute']=[{'index':3,'device':2,'name':'Speakers'},
                                            {'index':3,'device':4,'name':'Headphones'}]
        routes=pw.parse_graph([obj])['devices']['records'][0]['_sections']['ROUTES']
        self.assertEqual(routes['Selected Routes (resolved by reported index)'][0]['Name'],'Speakers')

    def test_malformed_schema_is_error_not_empty(self):
        with self.assertRaises(ValueError):
            pw.parse_graph([{'id':1,'type':'unknown','info':{}}])
        with self.assertRaises(ValueError):
            pw.parse_graph([{'type':'PipeWire:Interface:Node','info':{}}])
        self.assertEqual(pw.parse_graph([])['links']['state'],'Empty')


class PulseIndependentAudits(unittest.TestCase):
    def test_empty_object_cannot_become_phantom(self):
        with self.assertRaises(ValueError): pa._array({})
        self.assertEqual(pa._array([]),[])
        self.assertEqual(pa._array({'index':1,'name':'x'}),[{'index':1,'name':'x'}])

    def test_failed_query_not_counted_as_success(self):
        data={k:[] for k in pa.PULSE_KINDS}
        snap=pa.parse_pulse(data,errors={'sinks':'permission denied'})['endpoints']
        self.assertEqual(snap['state'],'Partial')
        self.assertNotIn('pactl --format=json list sinks',snap['sources'])
        self.assertIn('pactl --format=json list sinks',snap['attempted_sources'])
        self.assertTrue(any('sinks' in x for x in snap['failed_sources']))
        snap2=pa.parse_pulse({'cards':[]})['endpoints']
        self.assertNotIn(snap2['state'],('Collected','Empty'))


class _Signal:
    def __init__(self): self.records=[]
    def emit(self, *args): self.records.append(args)

class _SignalDescriptor:
    def __get__(self, instance, cls):
        if instance is None: return self
        if not hasattr(instance,'_test_signal'):
            instance._test_signal=_Signal()
        return instance._test_signal


class WorkerToWidgetContract(unittest.TestCase):
    """Execute *the actual source* worker and completion method with Qt signal doubles."""
    @classmethod
    def setUpClass(cls):
        source=Path(__file__).resolve().parents[1]/'applet.py'
        tree=ast.parse(source.read_text())
        names=('_normalise_acquisition','_count_description','_AcquisitionSignals','_AcquisitionTask')
        nodes=[n for n in tree.body if getattr(n,'name',None) in names]
        tab=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='AudioInspectorTab')
        cls.complete=next(n for n in tab.body if getattr(n,'name',None)=='_acquisition_completed')
        class QObject: pass
        class QRunnable: pass
        namespace={'QObject':QObject,'QRunnable':QRunnable,'pyqtSignal':lambda *a: _SignalDescriptor(),
                   '_VIEW_SPECS':{key:{'label':key} for key in ('cards','pcm','midi','devices','endpoints','streams','links')}}
        exec(compile(ast.Module(body=nodes+[cls.complete],type_ignores=[]),str(source),'exec'),namespace)
        cls.ns=namespace

    def _host(self, view):
        class Label:
            def __init__(self): self.value=''
            def setText(self, text): self.value=text
        class Host:
            def __init__(self):
                self._acquisitions={};self._datasets={};self._snapshots={};self._loaded_views=set()
                self._current_view=view;self.total_label_text='Total '+view
                self.modules_data=[];self.stats_label=Label();self.status=''
            def _populate_filter_choices(self): pass
            def filter_modules(self): pass
            def set_status(self,status): self.status=status
        return Host()

    def test_three_alsa_views_actual_worker_and_completion_contract(self):
        for view in ('cards','pcm','midi'):
            with self.subTest(view=view):
                one={'records':[{'sample':view}],'state':'Collected','notice':'',
                     'backend':'ALSA','source':'procfs','acquired':'now'}
                worker=self.ns['_AcquisitionTask'](view,lambda:one)
                worker.run()
                self.assertEqual(len(worker.signals.completed.records),1)
                key, snaps=worker.signals.completed.records[0]
                self.assertIn(view,snaps)
                host=self._host(view)
                self.ns['_acquisition_completed'](host,key,snaps)
                self.assertEqual(host._datasets[view],[{'sample':view}])
                self.assertEqual(host.stats_label.value,'Total '+view+': 1')
                self.assertIn(view,host._loaded_views)

    def test_failure_counter_never_claims_zero(self):
        counter=self.ns['_count_description']
        self.assertEqual(counter('Total Audio Streams',None),'Total Audio Streams: Not Collected')
        self.assertEqual(counter('Total Audio Streams',{'records':[],'state':'Collecting'}),'Total Audio Streams: Collecting...')
        self.assertEqual(counter('Total Audio Streams',{'records':[],'state':'Unavailable'}),'Total Audio Streams: Unavailable')
        self.assertEqual(counter('Total Audio Streams',{'records':[],'state':'Empty'}),'Total Audio Streams: 0')

    def test_invalid_collector_result_becomes_error_snapshot(self):
        worker=self.ns['_AcquisitionTask']('pcm',lambda: {'bad':'shape'})
        worker.run()
        self.assertEqual(worker.signals.completed.records[0][1]['pcm']['state'],'Error')
        host=self._host('pcm')
        self.ns['_acquisition_completed'](host,*worker.signals.completed.records[0])
        self.assertEqual(host.stats_label.value,'Total pcm: Error')


if __name__=='__main__':
    unittest.main(verbosity=2)
