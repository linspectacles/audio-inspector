"""Read-only inventory of an already-running user's PipeWire audio graph."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess

AUDIO_CLASSES = {'Audio/Sink', 'Audio/Source', 'Audio/Duplex', 'Audio/Source/Virtual', 'Audio/Sink/Virtual'}
STREAM_CLASSES = {'Stream/Output/Audio', 'Stream/Input/Audio'}


def _timestamp():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _info(obj):
    val = obj.get('info', {}) if isinstance(obj, dict) else {}
    return val if isinstance(val, dict) else {}


def _props(obj):
    val = _info(obj).get('props', {})
    return val if isinstance(val, dict) else {}


def _params(obj):
    val = _info(obj).get('params', {})
    return val if isinstance(val, dict) else {}


def _as_text(value, fallback='Not reported'):
    if value is None or value == '':
        return fallback
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _snapshot(records, timestamp, note='', state=None):
    return {'records': records, 'source': 'pw-dump (single read-only JSON graph snapshot)',
            'sources': ['pw-dump'], 'acquired': timestamp, 'backend': 'PipeWire',
            'state': state or ('Collected' if records else 'Empty'), 'notice': note}


def _metadata_defaults(objects):
    """Inspect exclusively the default session-policy Metadata store.

    Arbitrarily named metadata stores may use identical keys but cannot
    override the default store. Conflicting default-store claims are
    ambiguous, never resolved by object iteration order.
    """
    claims = {}
    notices = []
    for obj in objects:
        if 'Interface:Metadata' not in str(obj.get('type', '')):
            continue
        raw_props = obj.get('props')
        if not isinstance(raw_props, dict) or 'metadata.name' not in raw_props:
            raw_props = _props(obj)
        if raw_props.get('metadata.name') != 'default':
            continue
        items = obj.get('metadata')
        if items is None:
            items = _info(obj).get('metadata', [])
        if not isinstance(items, list):
            notices.append('Default metadata store has a non-list metadata field')
            continue
        for item in items:
            if not isinstance(item, dict):
                notices.append('Default metadata contains a malformed item')
                continue
            if item.get('subject') not in (None, 0, '0'):
                continue
            key = item.get('key')
            if key not in ('default.audio.sink', 'default.audio.source'):
                continue
            value = item.get('value')
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except (ValueError, TypeError):
                    notices.append(f'{key}: cannot decode default metadata value')
                    continue
            name = value.get('name') if isinstance(value, dict) else None
            if not isinstance(name, str) or not name:
                notices.append(f'{key}: no valid endpoint name in default metadata')
                continue
            claims.setdefault(key, set()).add(name)
    defaults = {}
    for key, names in claims.items():
        if len(names) == 1:
            defaults[key] = next(iter(names))
        else:
            notices.append(f'{key}: conflicting values in default metadata; no default can be established')
    return defaults, notices


def _param_entries(obj, key):
    value = _params(obj).get(key, [])
    return value if isinstance(value, list) else [value] if isinstance(value, dict) else []


def _truth(value):
    """PipeWire string properties are not Python booleans."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'on')
    return False


def _active_routes(obj):
    """Only resolve advertised route names through matching explicit indices."""
    active = [r for r in _param_entries(obj, 'Route') if isinstance(r, dict)]
    advertised = [r for r in _param_entries(obj, 'EnumRoute') if isinstance(r, dict)]
    selected = []
    for route in active:
        matches = [enum for enum in advertised if enum.get('index') == route.get('index')
                   and route.get('index') is not None
                   and (route.get('device') is None or enum.get('device') is None
                        or str(route.get('device')) == str(enum.get('device')))]
        match = matches[0] if len(matches) == 1 else None
        selected.append({'Index': _as_text(route.get('index')),
                         'Name': _as_text((match or route).get('name')),
                         'Description': _as_text((match or route).get('description')),
                         'Direction': _as_text((match or route).get('direction')),
                         'Device': _as_text(route.get('device')),
                         'Reported Active Route': route,
                         'Matched Advertised Route': match or 'No unique matching advertised route'})
    return selected, advertised


def _active_profile(obj, props):
    # The active Profile param is an index, not the first advertised EnumProfile.
    profiles = _param_entries(obj, 'Profile')
    enums = _param_entries(obj, 'EnumProfile')
    active = next((p for p in profiles if isinstance(p, dict) and p.get('index') is not None), None)
    if active is not None:
        match = next((p for p in enums if isinstance(p, dict) and p.get('index') == active.get('index')), None)
        return _as_text((match or active).get('name') or (match or active).get('description') or active.get('index'))
    # A property is useful only when it specifically identifies the active profile.
    return _as_text(props.get('device.profile.name') or props.get('device.profile.description'))


def _format_fields(obj, props):
    """A reported Format parameter takes precedence over configuration properties.

    Never silently present conflicting configured and negotiated values as one datum.
    When multiple Format candidates are returned, selection is ambiguous and the
    parameters remain visible in the details, rather than choosing the first.
    """
    fmts = _param_entries(obj, 'Format')
    selected = fmts[0] if len(fmts) == 1 and isinstance(fmts[0], dict) else {}
    ambiguous = len(fmts) > 1
    labels = {'Channels': ('channels', 'audio.channels'),
              'Format': ('format', 'audio.format'),
              'Sample Rate': ('rate', 'audio.rate'),
              'Channel Positions': ('position', 'audio.position')}
    result = {}
    origin = {}
    for label, (param_key, prop_key) in labels.items():
        if selected.get(param_key) is not None:
            result[label] = _as_text(selected[param_key])
            origin[label] = 'PipeWire Format parameter'
        elif ambiguous:
            result[label] = 'Not reported (multiple Format parameters)'
            origin[label] = 'Ambiguous; no single reported Format selected'
        else:
            result[label] = _as_text(props.get(prop_key))
            origin[label] = ('Audio configuration property' if props.get(prop_key) is not None else 'Not reported')
    result['Displayed Value Sources'] = origin
    result['Reported Format Parameters'] = fmts if fmts else 'Not reported'
    result['Reported Audio Properties'] = {
        k: v for k, v in props.items() if k.startswith(('audio.', 'format.', 'node.latency'))}
    result['Interpretation'] = ('Format parameters, where uniquely reported, are displayed above audio properties; '
                                'the two can differ. A Format parameter is not proof of audible playback.')
    return result


def _node_name(obj, identifier):
    p = _props(obj)
    return _as_text(p.get('node.description') or p.get('node.nick') or p.get('node.name'), identifier)


def parse_graph(objects, timestamp=None):
    """Classify one pw-dump snapshot, using only relationships present in the graph."""
    if not isinstance(objects, list) or any(not isinstance(o, dict) for o in objects):
        raise ValueError('pw-dump must return a JSON array of object dictionaries')
    for obj in objects:
        if 'info' in obj and obj['info'] is not None and not isinstance(obj['info'], dict):
            raise ValueError('Malformed PipeWire object info; no valid graph snapshot')
        if not isinstance(obj.get('type'), str) or not obj.get('type') or obj.get('id') is None:
            raise ValueError('Malformed PipeWire graph: each object needs a type and object ID')
        info = obj.get('info') or {}
        if 'props' in info and info['props'] is not None and not isinstance(info['props'], dict):
            raise ValueError(f'Malformed PipeWire props for object {obj["id"]}; no valid graph snapshot')
        if 'Interface:Link' in obj['type']:
            props = info.get('props') or {}
            out_id = info.get('output-node-id', props.get('link.output.node'))
            in_id = info.get('input-node-id', props.get('link.input.node'))
            if out_id is None or in_id is None:
                raise ValueError(f'PipeWire Link {obj["id"]} is missing endpoint identifiers; cannot claim empty links')
    if objects and not any('PipeWire:Interface:' in o['type'] for o in objects):
        raise ValueError('Unrecognized PipeWire object schema; cannot claim empty audio views')
    # pw-dump IDs identify exactly one graph object within a snapshot. Silently
    # overwriting a duplicate would invent an apparently complete inventory.
    by_id = {}
    for obj in objects:
        object_id = obj['id']
        if isinstance(object_id, bool) or not isinstance(object_id, (int, str)) or not str(object_id).strip():
            raise ValueError(f'Invalid PipeWire object ID: {object_id!r}')
        key = str(object_id)
        if key in by_id:
            raise ValueError(f'Duplicate PipeWire object ID {key}; cannot establish a valid graph snapshot')
        by_id[key] = obj
    timestamp = timestamp or _timestamp()
    nodes = {k: o for k, o in by_id.items() if 'Interface:Node' in str(o.get('type', ''))}
    ports = {k: o for k, o in by_id.items() if 'Interface:Port' in str(o.get('type', ''))}
    clients = {k: o for k, o in by_id.items() if 'Interface:Client' in str(o.get('type', ''))}
    defaults, metadata_notices = _metadata_defaults(objects)
    audio_nodes = {k for k, o in nodes.items()
                   if str(_props(o).get('media.class', '')).startswith(('Audio/', 'Stream/Output/Audio', 'Stream/Input/Audio'))}
    devices, endpoints, streams, links = [], [], [], []
    link_refs = {}

    # First pass resolves port/link relationships before presenting stream details.
    for key, obj in by_id.items():
        if 'Interface:Link' not in str(obj.get('type', '')):
            continue
        info, props = _info(obj), _props(obj)
        out_id = info.get('output-node-id', props.get('link.output.node'))
        in_id = info.get('input-node-id', props.get('link.input.node'))
        if out_id is None or in_id is None:
            raise ValueError(f'PipeWire Link {key} cannot be decoded: no endpoint IDs')
        out_node, in_node = str(out_id), str(in_id)
        if out_node not in audio_nodes and in_node not in audio_nodes:
            continue
        out_port_id = info.get('output-port-id', props.get('link.output.port'))
        in_port_id = info.get('input-port-id', props.get('link.input.port'))
        out_port, in_port = (str(x) if x is not None else '' for x in (out_port_id, in_port_id))
        out_p, in_p = _props(ports.get(out_port)), _props(ports.get(in_port))
        out_name, in_name = _node_name(nodes.get(out_node), out_node), _node_name(nodes.get(in_node), in_node)
        out_port_name = _as_text(out_p.get('port.name'), out_port or 'Not reported')
        in_port_name = _as_text(in_p.get('port.name'), in_port or 'Not reported')
        state = _as_text(info.get('state'))
        links.append({'output_node': out_name, 'output_port': out_port_name,
                      'input_node': in_name, 'input_port': in_port_name,
                      'state': state, '_filter_values': [state], '_sections': {
                          'LINK': {'Object ID': key, 'State': state,
                                   'Active Connection': ('Yes' if state.lower() == 'active' else 'No (not in active state)'),
                                   'Interpretation': 'A reported Link object exists; only state active confirms an active direct graph connection, not audible sound.'},
                          'OUTPUT': {'Node ID': out_node, 'Node': out_name, 'Port ID': out_port or 'Not reported',
                                     'Port Name': out_port_name,
                                     'Direction': _as_text(_info(ports.get(out_port)).get('direction', out_p.get('port.direction')))},
                          'INPUT': {'Node ID': in_node, 'Node': in_name, 'Port ID': in_port or 'Not reported',
                                    'Port Name': in_port_name,
                                    'Direction': _as_text(_info(ports.get(in_port)).get('direction', in_p.get('port.direction')))},
                          'RELATIONSHIPS': {'Output Media Class': _as_text(_props(nodes.get(out_node)).get('media.class')),
                                            'Input Media Class': _as_text(_props(nodes.get(in_node)).get('media.class'))}}})
        link_refs.setdefault(out_node, []).append({'Link ID': key, 'Role': 'Output', 'Peer Node ID': in_node,
                                                   'Peer': in_name, 'Port': out_port_name, 'Peer Port': in_port_name,
                                                   'State': state})
        link_refs.setdefault(in_node, []).append({'Link ID': key, 'Role': 'Input', 'Peer Node ID': out_node,
                                                  'Peer': out_name, 'Port': in_port_name, 'Peer Port': out_port_name,
                                                  'State': state})

    for key, obj in by_id.items():
        kind, props, info = str(obj.get('type', '')), _props(obj), _info(obj)
        if 'Interface:Device' in kind:
            media_class = str(props.get('media.class', ''))
            device_api = str(props.get('device.api', ''))
            if not (media_class.startswith('Audio/') or device_api in ('alsa', 'bluez5', 'v4l2-audio') or
                    str(props.get('device.description', '')).lower().find('audio') != -1):
                continue
            desc = _as_text(props.get('device.description') or props.get('device.nick') or props.get('device.name'))
            profile = _active_profile(obj, props)
            routes, enums = _active_routes(obj)
            profiles = _param_entries(obj, 'EnumProfile')
            devices.append({'device': desc, 'id': key, 'backend': 'PipeWire', 'description': desc,
                            'profile': profile, 'state': _as_text(info.get('state')),
                            '_filter_values': ['PipeWire'], '_sections': {
                                'DEVICE': {'Object ID': key, 'Description': desc,
                                           'Media Class': _as_text(media_class), 'Device API': _as_text(device_api),
                                           'Name': _as_text(props.get('device.name'))},
                                'PROFILES': {'Active Profile': profile, 'Reported Profiles': profiles or 'Not reported',
                                             'Raw Profile Parameters': _param_entries(obj, 'Profile') or 'Not reported'},
                                'ROUTES': {'Selected Routes (resolved by reported index)': routes or 'Not reported',
                                           'Selected/Reported Routes': _param_entries(obj, 'Route') or 'Not reported',
                                           'Available Routes': enums or 'Not reported'},
                                'ASSOCIATIONS': {k: v for k, v in props.items() if k.startswith(('api.alsa.', 'alsa.', 'device.bus'))},
                                'PROPERTIES': dict(props)}})
        elif 'Interface:Node' in kind:
            media_class = str(props.get('media.class', ''))
            if not (media_class.startswith(('Audio/Sink', 'Audio/Source', 'Audio/Duplex')) or
                    media_class in STREAM_CLASSES):
                continue
            name = _as_text(props.get('node.name'), key)
            desc = _as_text(props.get('node.description') or props.get('node.nick') or props.get('media.name'), name)
            state = _as_text(info.get('state'))
            formats = _format_fields(obj, props)
            device_id = props.get('device.id')
            associated = by_id.get(str(device_id)) if device_id is not None else None
            if media_class in STREAM_CLASSES:
                direction = 'Playback' if media_class == 'Stream/Output/Audio' else 'Capture'
                client_id = props.get('client.id')
                client = clients.get(str(client_id)) if client_id is not None else None
                client_p = _props(client)
                app = _as_text(props.get('application.name') or client_p.get('application.name'))
                pid = props.get('application.process.id') or client_p.get('application.process.id')
                target = props.get('target.object')
                observed = link_refs.get(key, [])
                active_peers, reported_endpoint_links = [], []
                for link in observed:
                    peer = nodes.get(link['Peer Node ID'])
                    peer_class = str(_props(peer).get('media.class', ''))
                    direct_endpoint = (
                        (direction == 'Playback' and link['Role'] == 'Output' and peer_class.startswith('Audio/Sink')) or
                        (direction == 'Capture' and link['Role'] == 'Input' and peer_class.startswith('Audio/Source')))
                    if direct_endpoint:
                        reported_endpoint_links.append({'Endpoint': link['Peer'], 'State': link['State'], 'Link ID': link['Link ID']})
                        if link['State'].strip().lower() == 'active':
                            active_peers.append(link['Peer'])
                observed_targets = list(dict.fromkeys(active_peers))
                displayed_target = ('; '.join(observed_targets) if observed_targets else
                                    _as_text(target))
                streams.append({'stream': desc, 'application': app, 'direction': direction,
                                'state': state, 'target': displayed_target, '_filter_values': [direction],
                                '_sections': {'STREAM': {'Object ID': key, 'Node Name': name,
                                                         'Media Class': media_class, 'Direction': direction, 'State': state},
                                              'APPLICATION': {'Application Name': app, 'PID': _as_text(pid),
                                                              'Client Object ID': _as_text(client_id)},
                                              'FORMAT': formats,
                                              'ROUTING': {'Requested Target (reported)': _as_text(target),
                                                          'Observed Active Direct Endpoints': observed_targets or 'None confirmed active',
                                                          'Reported Direct Endpoint Links (all states)': reported_endpoint_links or 'None reported',
                                                          'Target Column Basis': ('Observed active direct graph links' if observed_targets else 'Requested target property (not verified as active)' if target is not None else 'Not reported'),
                                                          'Observed Graph Links (all states)': observed or 'No links in the collected graph snapshot',
                                                          'Indirect/Intermediate Routing': 'Not resolved: a direct link to an intermediate node is not proof of a final sink/source',
                                                          'Interpretation': 'Only active direct links count as connected endpoints; neither a Link nor a running stream proves audible sound or capture.'},
                                              'PROPERTIES': dict(props)}})
            else:
                typ = 'Sink' if media_class.startswith('Audio/Sink') else 'Source' if media_class.startswith('Audio/Source') else 'Duplex'
                monitor_of = props.get('monitor.of')
                if typ == 'Source' and ((monitor_of is not None and
                                         str(monitor_of).strip().lower() not in ('', 'none', 'false', '-1')) or
                                        _truth(props.get('node.monitor')) or
                                        str(props.get('node.name', '')).endswith('.monitor')):
                    typ = 'Monitor Source'
                elif typ in ('Source', 'Sink') and media_class.endswith('/Virtual'):
                    typ = 'Virtual ' + typ
                def_key = 'default.audio.sink' if 'Sink' in typ else 'default.audio.source'
                selected = defaults.get(def_key)
                is_default = ('Yes' if selected == name else 'No') if selected else 'Not reported'
                endpoints.append({'name': desc, 'type': typ, 'state': state, 'default': is_default,
                                  'channels': formats['Channels'], 'format': formats['Format'],
                                  '_filter_values': [typ], '_sections': {
                                      'IDENTITY': {'Object ID': key, 'Node Name': name, 'Description': desc,
                                                   'Media Class': media_class},
                                      'STATE': {'Reported State': state, 'Default': is_default,
                                                'Monitor Indicator': _as_text(props.get('node.monitor')),
                                                'Monitor Of': _as_text(monitor_of),
                                                'Default Metadata Name': selected or 'Not reported'},
                                      'AUDIO': formats,
                                      'ROUTING': {'Associated Device ID': _as_text(device_id),
                                                  'Associated Device': _as_text(_props(associated).get('device.description')),
                                                  'Requested Target': _as_text(props.get('target.object')),
                                                  'Observed Graph Links': link_refs.get(key, []) or 'None in snapshot'},
                                      'PROPERTIES': dict(props)}})
    snapshots = {key: _snapshot(rows, timestamp) for key, rows in
                 (('devices', devices), ('endpoints', endpoints), ('streams', streams), ('links', links))}
    if metadata_notices:
        snapshots['endpoints']['state'] = 'Partial'
        snapshots['endpoints']['notice'] = ('Cannot determine every authoritative default endpoint: '
                                            + '; '.join(metadata_notices))
    return snapshots


def _daemon_pids(name):
    """Current-user PIDs with exact executable or comm identity.

    A prefix match is unsafe: ``pipewire-pulse`` is not ``pipewire``.
    The service names checked here fit within Linux's 15-byte comm limit.
    """
    uid = os.geteuid()
    found = []
    try:
        for entry in Path('/proc').iterdir():
            if not entry.name.isdigit():
                continue
            try:
                if entry.stat().st_uid != uid:
                    continue
                comm = (entry / 'comm').read_text(errors='replace').strip()
                if comm == name or (entry / 'exe').resolve().name == name:
                    found.append(entry)
            except (OSError, ValueError):
                continue
    except OSError:
        pass
    return found


def _running_server(name):
    return bool(_daemon_pids(name))


def _socket_owned_by_daemon(path, name):
    """Prefer FD ownership; permit live server/socket corroboration if fd is hidden.

    An unowned socket file alone is never sufficient. The fallback requires both
    a same-UID running daemon and the socket in the kernel Unix-socket registry.
    This reduces false negatives with hidepid/other fd restrictions, but cannot
    prove activation is impossible in every session configuration.
    """
    path = Path(path)
    try:
        if not path.is_socket() or path.stat().st_uid != os.geteuid():
            return False
        daemon_pids = _daemon_pids(name)
        if not daemon_pids:
            return False
        unix_lines = Path('/proc/net/unix').read_text(errors='replace').splitlines()[1:]
        matches = [parts for line in unix_lines if
                   len(parts := line.split(maxsplit=7)) >= 8 and parts[7] == str(path)]
        if not matches:
            return False
        inode_ids = {parts[6] for parts in matches}
        fd_visibility_blocked = False
        for pid in daemon_pids:
            try:
                for fd in (pid / 'fd').iterdir():
                    try:
                        target = os.readlink(fd)
                        if target.startswith('socket:[') and target[8:-1] in inode_ids:
                            return True
                    except (OSError, ValueError):
                        continue
            except (OSError, ValueError):
                fd_visibility_blocked = True
                continue
        # Only allow fallback when process FD information is actually inaccessible;
        # an inspected daemon with no matching socket is not confirmed as owner.
        return fd_visibility_blocked
    except (OSError, ValueError):
        return False


def _endpoint_exists():
    remote = os.environ.get('PIPEWIRE_REMOTE', 'pipewire-0')
    runtime = Path(os.environ.get('PIPEWIRE_RUNTIME_DIR') or os.environ.get('XDG_RUNTIME_DIR', '/nonexistent'))
    path = Path(remote) if '/' in remote else runtime / remote
    return _socket_owned_by_daemon(path, 'pipewire')


def collect_pipewire():
    if not shutil.which('pw-dump'):
        return {'state': 'Unavailable', 'notice': 'pw-dump not installed.', 'snapshots': {}}
    if not _endpoint_exists():
        return {'state': 'Unavailable', 'notice': 'No accessible current-user PipeWire socket and running daemon could be corroborated; no connection attempted.', 'snapshots': {}}
    if not _running_server('pipewire'):
        return {'state': 'Unavailable', 'notice': 'A running current-user PipeWire daemon could not be confirmed; no connection attempted.', 'snapshots': {}}
    try:
        completed = subprocess.run(['pw-dump'], capture_output=True, text=True,
                                   timeout=5, check=False)
        if completed.returncode:
            msg = (completed.stderr or 'pw-dump connection failed.').strip()[:400]
            state = 'Restricted' if any(s in msg.lower() for s in ('permission denied', 'access denied')) else 'Error'
            return {'state': state, 'notice': msg, 'snapshots': {}}
        snaps = parse_graph(json.loads(completed.stdout), timestamp=_timestamp())
        return {'state': 'Collected', 'notice': '', 'snapshots': snaps}
    except (subprocess.TimeoutExpired, OSError, ValueError, TypeError) as exc:
        return {'state': 'Error', 'notice': f'PipeWire JSON collection failed: {exc}', 'snapshots': {}}
