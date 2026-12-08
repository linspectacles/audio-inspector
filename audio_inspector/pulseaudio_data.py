"""Read-only native PulseAudio fallback; never starts or modifies an audio server."""
from __future__ import annotations

from datetime import datetime
import json
import os
import re
import shutil
import subprocess

from .pipewire_data import _running_server, _socket_owned_by_daemon

PULSE_KINDS = ('cards', 'sinks', 'sources', 'sink-inputs', 'source-outputs', 'clients')


def _when():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _str(value, fallback='Not reported'):
    if value is None or value == '':
        return fallback
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _properties(obj):
    data = obj.get('properties') or obj.get('proplist') or {}
    return data if isinstance(data, dict) else {}


def _array(data):
    if isinstance(data, list):
        # An array's individual members are independently validated later. One
        # malformed member must not discard identifiable neighboring records.
        return data
    # Some pactl versions return a single object; it must have an identity.
    # Empty/undecodable JSON dictionaries are not phantom audio devices.
    if isinstance(data, dict) and (data.get('index') is not None or data.get('name')):
        return [data]
    raise ValueError('Invalid pactl JSON: expected a list or identifiable record')


def _sample_spec(obj):
    spec = obj.get('sample_specification', obj.get('sample spec'))
    if isinstance(spec, dict):
        return {'channels': spec.get('channels'), 'format': spec.get('format'),
                'rate': spec.get('rate'), 'raw': spec}
    if isinstance(spec, str):
        # Official pactl JSON uses a single string like "s16le 2ch 48000Hz".
        match = re.fullmatch(r'\s*(\S+)\s+(\d+)\s*ch\s+(\d+)\s*Hz\s*', spec, re.I)
        if match:
            return {'format': match.group(1), 'channels': int(match.group(2)),
                    'rate': int(match.group(3)), 'raw': spec}
        return {'format': None, 'channels': None, 'rate': None, 'raw': spec}
    return {'format': None, 'channels': None, 'rate': None, 'raw': spec}


def _validate_records(kind, entries):
    """Keep only identifiable pactl records; a malformed record is never an object.

    Validation is per query so a bad card cannot invalidate successful sinks.
    Indices are runtime IDs, not stable hardware identities.
    """
    valid, issues, seen = [], [], set()
    must_have_name = kind in ('cards', 'sinks', 'sources')
    for position, obj in enumerate(entries, 1):
        label = f'{kind} record {position}'
        if not isinstance(obj, dict):
            issues.append(f'{label}: not an object')
            continue
        identifier = obj.get('index')
        if (isinstance(identifier, bool) or
                not (isinstance(identifier, int) and identifier >= 0 or
                     isinstance(identifier, str) and identifier.isdecimal())):
            issues.append(f'{label}: missing or invalid index')
            continue
        key = str(int(identifier))
        if key in seen:
            issues.append(f'{label}: duplicate index {key}; not inventing another object')
            continue
        if must_have_name and (not isinstance(obj.get('name'), str) or not obj['name'].strip()):
            issues.append(f'{label}: missing required endpoint/card name')
            continue
        seen.add(key)
        valid.append(obj)
    return valid, issues


def _snapshot(records, kinds, timestamp, *, errors=None, issues=None, times=None, note=''):
    errors, issues, times = errors or {}, issues or {}, times or {}
    commands = ['pactl info'] + [f'pactl --format=json list {kind}' for kind in kinds]
    failed = [kind for kind in kinds if kind in errors]
    good = [kind for kind in kinds if kind not in errors]
    malformed = [kind for kind in good if issues.get(kind)]
    reliable = [kind for kind in good if not issues.get(kind)]
    if not good:
        state = ('Restricted' if failed and all('permission denied' in errors[x].lower() or
                                              'access denied' in errors[x].lower() for x in failed)
                 else 'Error')
    elif failed or malformed:
        # Valid rows or at least one independently valid query establish partial
        # coverage; an entirely invalid single-query view is an Error, not Empty.
        state = 'Partial' if records or reliable else 'Error'
    else:
        state = 'Collected' if records else 'Empty'
    note_parts = [note] if note else []
    if failed:
        note_parts.append('Failed queries: ' + '; '.join(f'{kind}: {errors[kind]}' for kind in failed))
    if malformed:
        note_parts.append('Rejected malformed records: ' + '; '.join(
            f'{kind}: ' + '; '.join(issues[kind]) for kind in malformed))
    note_parts.append('Separate pactl requests are not an atomic audio-session snapshot.')
    relevant_times = {kind: times[kind] for kind in ('info', *kinds) if kind in times}
    executed = ['pactl info'] + [f'pactl --format=json list {kind}' for kind in good]
    failures = ([f'pactl --format=json list {kind} — {errors[kind]}' for kind in failed] +
                [f'pactl --format=json list {kind} — {item}'
                 for kind in malformed for item in issues[kind]])
    return {'records': records, 'source': '; '.join(commands), 'sources': executed,
            'attempted_sources': commands, 'failed_sources': failures,
            'source_times': relevant_times, 'state': state, 'acquired': timestamp,
            'notice': ' '.join(note_parts), 'backend': 'Native PulseAudio'}


def parse_pulse(data, info='', timestamp=None, errors=None, times=None):
    if not isinstance(data, dict):
        raise ValueError('PulseAudio data must be per-query JSON record arrays')
    for kind in PULSE_KINDS:
        if kind in data and not isinstance(data[kind], list):
            raise ValueError(f'Malformed PulseAudio response for {kind}: expected a record array')
    timestamp, errors, times = timestamp or _when(), dict(errors or {}), times or {}
    issues = {}
    # A successful command may contain invalid individual records. Preserve its
    # source as executed, but make the affected view Partial or Error.
    data = dict(data)
    for kind in PULSE_KINDS:
        if kind in data and kind not in errors:
            data[kind], rejected = _validate_records(kind, data[kind])
            if rejected:
                issues[kind] = rejected
    # Missing required query output is not evidence of an empty list.
    for kind in PULSE_KINDS:
        if kind not in data and kind not in errors:
            errors[kind] = 'Query result was not supplied'
    defaults = {}
    for line in info.splitlines():
        if ':' in line:
            key, value = line.split(':', 1)
            defaults[key.strip().lower()] = value.strip()
    cards = []
    for obj in data.get('cards', []):
        props = _properties(obj)
        name = _str(obj.get('name'))
        active = obj.get('active_profile', obj.get('active profile'))
        profile = (active.get('name') if isinstance(active, dict) else active) or 'Not reported'
        cards.append({'device': name, 'id': _str(obj.get('index')), 'backend': 'Native PulseAudio',
                      'description': _str(props.get('device.description'), name), 'profile': profile,
                      'state': _str(obj.get('state')), '_filter_values': ['Native PulseAudio'],
                      '_sections': {'DEVICE': {'Card Name': name, 'Card Index': _str(obj.get('index')),
                                               'Driver': _str(obj.get('driver'))},
                                    'PROFILES': {'Active Profile': profile,
                                                 'Available Profiles': obj.get('profiles') or 'Not reported'},
                                    'ROUTES': {'Ports': obj.get('ports') or 'Not reported'},
                                    'ASSOCIATIONS': {k: v for k, v in props.items() if k.startswith(('alsa.', 'device.'))},
                                    'PROPERTIES': props}})
    endpoints = []
    for kind, endpoint_type, default_key in (('sinks', 'Sink', 'default sink'), ('sources', 'Source', 'default source')):
        for obj in data.get(kind, []):
            name, props, spec = _str(obj.get('name')), _properties(obj), _sample_spec(obj)
            is_default = ('Yes' if defaults.get(default_key) == name else 'No') if defaults.get(default_key) else 'Not reported'
            monitor_of = obj.get('monitor_of_sink')
            monitor = (endpoint_type == 'Source' and monitor_of is not None and
                       str(monitor_of).lower() not in ('n/a', 'none', '4294967295', '-1'))
            subtype = 'Monitor Source' if monitor else endpoint_type
            endpoints.append({'name': _str(obj.get('description'), name), 'type': subtype,
                              'state': _str(obj.get('state')), 'default': is_default,
                              'channels': _str(spec['channels']), 'format': _str(spec['format']),
                              '_filter_values': [subtype], '_sections': {
                                  'IDENTITY': {'Name': name, 'Index': _str(obj.get('index')),
                                               'Description': _str(obj.get('description')), 'Type': subtype},
                                  'STATE': {'Reported State': _str(obj.get('state')), 'Default': is_default,
                                            'Mute': _str(obj.get('mute'))},
                                  'AUDIO': {'Channels': _str(spec['channels']), 'Format': _str(spec['format']),
                                            'Sample Rate': _str(spec['rate']),
                                            'Original Sample Specification': _str(spec['raw']),
                                            'Channel Map': _str(obj.get('channel_map')),
                                            'Volume': _str(obj.get('volume'))},
                                  'ROUTING': {'Card Index': _str(obj.get('card')),
                                              'Active Port': _str(obj.get('active_port')),
                                              'Reported Ports': obj.get('ports') or 'Not reported',
                                              'Monitor Of Sink': _str(monitor_of)},
                                  'PROPERTIES': props}})
    clients = {str(c.get('index')): c for c in data.get('clients', []) if c.get('index') is not None}
    sinks = {str(o.get('index')): o for o in data.get('sinks', []) if o.get('index') is not None}
    sources = {str(o.get('index')): o for o in data.get('sources', []) if o.get('index') is not None}
    streams = []
    for kind, direction, target_key, targets in (('sink-inputs', 'Playback', 'sink', sinks),
                                                 ('source-outputs', 'Capture', 'source', sources)):
        for obj in data.get(kind, []):
            props = _properties(obj)
            client_id = obj.get('client')
            client_props = _properties(clients.get(str(client_id), {}))
            app = _str(props.get('application.name') or client_props.get('application.name'))
            pid = props.get('application.process.id') or client_props.get('application.process.id')
            name = _str(props.get('media.name') or obj.get('name') or app)
            target_id = obj.get(target_key)
            target_obj = targets.get(str(target_id), {})
            target_name = _str(target_obj.get('name'))
            target = (f'{target_id} — {target_name}' if target_name != 'Not reported' else _str(target_id))
            # Corked is not the same datum as a stream's runtime state.
            state = _str(obj.get('state'))
            corked = obj.get('corked')
            stream_spec = _sample_spec(obj)
            streams.append({'stream': name, 'application': app, 'direction': direction,
                            'state': state, 'target': target, '_filter_values': [direction],
                            '_sections': {'STREAM': {'Stream ID': _str(obj.get('index')),
                                                     'Description': name, 'Direction': direction,
                                                     'Reported State': state,
                                                     'Corked': 'Yes' if corked is True else 'No' if corked is False else 'Not reported'},
                                          'APPLICATION': {'Name': app, 'PID': _str(pid),
                                                          'Client Index': _str(client_id)},
                                          'FORMAT': {'Sample Specification': _str(stream_spec['raw']),
                                                     'Format': _str(stream_spec['format']),
                                                     'Sample Rate': _str(stream_spec['rate']),
                                                     'Channels': _str(stream_spec['channels']),
                                                     'Channel Map': _str(obj.get('channel_map'))},
                                          'ROUTING': {'Reported Target Index': _str(target_id),
                                                      'Resolved Target': target,
                                                      'Note': 'Target inferred only from matching indices in the collected query results; queries are sequential.'},
                                          'PROPERTIES': props}})
    # Only affected dependencies make a given view Partial.
    result = {
        'devices': _snapshot(cards, ('cards',), timestamp, errors=errors, issues=issues, times=times),
        'endpoints': _snapshot(endpoints, ('sinks', 'sources'), timestamp, errors=errors, issues=issues, times=times,
                               note='Defaults come from pactl info; they can change during sequential queries.'),
        'streams': _snapshot(streams, ('sink-inputs', 'source-outputs', 'clients'), timestamp,
                             errors=errors, issues=issues, times=times, note='Client details are supplementary to stream inventory.'),
        'links': {'records': [], 'source': 'Native PulseAudio (no PipeWire graph query)',
                  'sources': [], 'state': 'Unsupported', 'acquired': timestamp,
                  'notice': 'Native PulseAudio does not expose PipeWire port/link graph objects.',
                  'backend': 'Native PulseAudio'},
    }
    return result


def _verify_socket():
    """Do not awaken a systemd socket-activated but inactive native PulseAudio daemon."""
    from pathlib import Path
    server = os.environ.get('PULSE_SERVER', '')
    if server and not server.startswith('unix:') and not server.startswith('/'):
        return False
    path = (Path(server[5:]) if server.startswith('unix:') else Path(server)
            if server else Path(os.environ.get('PULSE_RUNTIME_PATH') or
                                (Path(os.environ.get('XDG_RUNTIME_DIR', '/nonexistent')) / 'pulse')) / 'native')
    return _socket_owned_by_daemon(path, 'pulseaudio')


def collect_pulseaudio():
    if not shutil.which('pactl'):
        return {'state': 'Unavailable', 'notice': 'pactl not installed.', 'snapshots': {}}
    if not _verify_socket() or not _running_server('pulseaudio'):
        return {'state': 'Unavailable', 'notice': 'No accessible current-user native PulseAudio socket and running daemon could be corroborated; no connection attempted.', 'snapshots': {}}
    env = dict(os.environ, PULSE_NOAUTOSPAWN='1', LC_ALL='C', LANG='C')
    try:
        info = subprocess.run(['pactl', 'info'], env=env, capture_output=True,
                              text=True, timeout=4, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'state': 'Error', 'notice': f'PulseAudio server info query failed: {exc}', 'snapshots': {}}
    if info.returncode:
        msg = (info.stderr or 'PulseAudio server connection failed').strip()[:400]
        return {'state': 'Restricted' if 'permission denied' in msg.lower() else 'Error',
                'notice': msg, 'snapshots': {}}
    match = re.search(r'^Server Name:\s*(.+)$', info.stdout, re.M | re.I)
    server_name = match.group(1).strip() if match else ''
    if not server_name:
        return {'state': 'Error', 'notice': 'pactl info did not identify the audio server; cannot safely treat it as native PulseAudio.', 'snapshots': {}}
    if 'pipewire' in server_name.lower():
        return {'state': 'Unsupported', 'notice': 'PipeWire PulseAudio compatibility service; not a separate native backend.', 'snapshots': {}}
    if 'pulseaudio' not in server_name.lower():
        return {'state': 'Unsupported', 'notice': f'Unrecognized PulseAudio-compatible server identity: {server_name}', 'snapshots': {}}
    data, errors, times = {}, {}, {'info': _when()}
    for kind in PULSE_KINDS:
        try:
            result = subprocess.run(['pactl', '--format=json', 'list', kind], env=env,
                                    capture_output=True, text=True, timeout=5, check=False)
            times[kind] = _when()
            if result.returncode:
                errors[kind] = (result.stderr or f'{kind} request failed').strip()[:300]
                data[kind] = []
                continue
            data[kind] = _array(json.loads(result.stdout))
        except (subprocess.TimeoutExpired, OSError, ValueError, TypeError) as exc:
            times[kind] = _when()
            errors[kind] = f'{type(exc).__name__}: {exc}'
            data[kind] = []
    try:
        snapshots = parse_pulse(data, info.stdout, timestamp=_when(), errors=errors, times=times)
    except (ValueError, TypeError) as exc:
        return {'state': 'Error', 'notice': f'PulseAudio data parsing failed: {exc}', 'snapshots': {}}
    states = [snapshots[key]['state'] for key in ('devices', 'endpoints', 'streams')]
    overall = ('Error' if all(state in ('Error', 'Restricted') for state in states) else
               'Partial' if any(state in ('Partial', 'Error', 'Restricted') for state in states) else
               'Collected')
    notices = [f'{k}: {v}' for k, v in errors.items()]
    notices += [f'{view}: {snapshots[view]["notice"]}' for view in ('devices', 'endpoints', 'streams')
                if 'Rejected malformed records:' in snapshots[view].get('notice', '')]
    return {'state': overall, 'notice': '; '.join(notices),
            'snapshots': snapshots, 'server': server_name}
