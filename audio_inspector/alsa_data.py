"""Read-only ALSA procfs acquisition; never opens a device or control node."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
import threading

ALSA_ROOT = Path('/proc/asound')
_READ_CONTEXT = threading.local()  # Worker-local error details: never shared across scans.


def _when():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _read(path):
    """Read once, retaining the real errno for state/provenance classification."""
    path = str(path)
    failures = getattr(_READ_CONTEXT, 'failures', None)
    if failures is None:
        failures = _READ_CONTEXT.failures = {}
    failures.pop(path, None)
    try:
        return Path(path).read_text(encoding='utf-8', errors='replace')
    except PermissionError as exc:
        failures[path] = ('Restricted', f'{type(exc).__name__}: {exc}')
    except FileNotFoundError as exc:
        failures[path] = ('Unavailable', f'{type(exc).__name__}: {exc}')
    except (OSError, ValueError) as exc:
        failures[path] = ('Error', f'{type(exc).__name__}: {exc}')
    return None


def _absence(path):
    """Never infer permission denial merely because a source path exists."""
    recorded = getattr(_READ_CONTEXT, 'failures', {}).get(str(path))
    if recorded:
        return recorded[0]
    try:
        Path(path).stat()
    except FileNotFoundError:
        return 'Unavailable'
    except PermissionError:
        return 'Restricted'
    except OSError:
        return 'Error'
    return 'Error'  # A failed read of an existing path has an unknown error.


def _read_problem(path):
    recorded = getattr(_READ_CONTEXT, 'failures', {}).get(str(path))
    return recorded[1] if recorded else f'{_absence(path)} (exact cause unavailable)'


def _missing_state(paths):
    states = [_absence(path) for path in paths]
    return ('Error' if 'Error' in states else 'Restricted' if 'Restricted' in states
            else 'Unavailable')


def _snapshot(records, source, state='Collected', notice='', sources=None, *, attempted=None, failures=None):
    """Keep attempted, successfully read and failed paths separate (also for exports)."""
    read = list(sources) if sources is not None else [source]
    return {'records': records, 'source': source, 'sources': read,
            'attempted_sources': list(attempted) if attempted is not None else list(read),
            'failed_sources': list(failures or []),
            'state': ('Empty' if not records else 'Collected') if state == 'Collected' else state,
            'notice': notice, 'acquired': _when(), 'backend': 'ALSA'}


def _not_readable(path):
    state = _absence(path)
    return _snapshot([], str(path), state, f'Cannot read {path}: {_read_problem(path)}.',
                     sources=[], attempted=[str(path)], failures=[str(path)])


def _device_inventory(text, card):
    devices = {'Raw MIDI': [], 'Hardware Dependent': [], 'PCM Mappings': [],
               'Control Mappings': [], 'Other': []}
    for line in text.splitlines():
        match = re.search(r'\[\s*(\d+)\s*-\s*(\d+)\s*\]\s*:\s*(.*)$', line)
        if not match or int(match.group(1)) != card:
            continue
        description = match.group(3).lower()
        group = ('Raw MIDI' if 'raw midi' in description else
                 'Hardware Dependent' if 'hardware dependent' in description or 'hwdep' in description else
                 'PCM Mappings' if 'digital audio' in description or 'pcm' in description else
                 'Control Mappings' if 'control' in description else 'Other')
        if line.strip() not in devices[group]:
            devices[group].append(line.strip())
    return devices


def _supplementary_issues(path, content, kind):
    """Validate supplementary inventories and runtime identities, including duplicates.

    Duplicate identifiers cannot establish additional distinct records, and a
    partially parsed source cannot certify that a category has zero entries.
    """
    issues = []
    if content is None:
        return issues
    seen = set()
    for number, line in enumerate(content.splitlines(), 1):
        if not line.strip():
            continue
        identity = None
        if kind == 'modules':
            m = re.fullmatch(r'\s*(\d+)\s+(\S+)\s*', line)
            valid = m is not None
            if valid:
                identity = int(m.group(1))
        elif kind == 'pcm':
            m = re.match(r'^\s*(\d+)-(\d+):\s*(.*)$', line)
            valid = bool(m and m.group(3).split(' : ')[0].strip() and
                         re.search(r'\b(?:playback|capture)\s+\d+\b', line, re.I))
            if valid:
                identity = (int(m.group(1)), int(m.group(2)))
        elif kind == 'devices':
            m = re.match(r'^\s*(\d+)\s*:\s*(?:\[\s*\d+(?:\s*-\s*\d+)?\s*\]\s*:\s*)?\S.*$', line)
            valid = m is not None
            if valid:
                identity = int(m.group(1))
        else:
            raise ValueError(f'Unknown supplementary ALSA source: {kind}')
        if not valid:
            issues.append(f'{path}: unrecognized {kind} line {number}: {line.strip()[:160]}')
        elif identity in seen:
            issues.append(f'{path}: duplicate {kind} identity {identity} on line {number}')
        else:
            seen.add(identity)
    return issues


def collect_cards(root=ALSA_ROOT):
    root = Path(root)
    path = root / 'cards'
    content = _read(path)
    if content is None:
        return _not_readable(path)
    # A complete primary-source declaration establishes zero ALSA cards.
    # Supplementary procfs inventories are not needed to verify this state;
    # avoid turning absent optional files into a false Partial result.
    if re.fullmatch(r'\s*---\s*no\s+soundcards\s*---\s*', content, flags=re.IGNORECASE):
        return _snapshot([], str(path), 'Empty',
                         'The kernel reports no ALSA sound cards in /proc/asound/cards.',
                         sources=[str(path)], attempted=[str(path)], failures=[])
    mod_path, pcm_path, dev_path = root / 'modules', root / 'pcm', root / 'devices'
    modules, pcm_text, device_text = _read(mod_path), _read(pcm_path), _read(dev_path)
    inputs = ((path, content), (mod_path, modules), (pcm_path, pcm_text), (dev_path, device_text))
    missing = [str(p) for p, text in inputs[1:] if text is None]
    supplementary_issues = (
        _supplementary_issues(mod_path, modules, 'modules') +
        _supplementary_issues(pcm_path, pcm_text, 'pcm') +
        _supplementary_issues(dev_path, device_text, 'devices'))
    pcm_complete = pcm_text is not None and not _supplementary_issues(pcm_path, pcm_text, 'pcm')
    devices_complete = device_text is not None and not _supplementary_issues(dev_path, device_text, 'devices')
    driver_by_index = {}
    ambiguous_drivers = set()
    for line in (modules or '').splitlines():
        m = re.fullmatch(r'\s*(\d+)\s+(\S+)\s*', line)
        if m:
            ident = int(m.group(1))
            if ident in driver_by_index:
                ambiguous_drivers.add(ident)
            else:
                driver_by_index[ident] = m.group(2)
    for ident in ambiguous_drivers:
        driver_by_index.pop(ident, None)  # Never choose the last conflicting mapping.
    records = []
    lines = content.splitlines()
    malformed = []
    seen_cards = set()
    for pos, line in enumerate(lines):
        m = re.match(r'^\s*(\d+)\s+\[([^]]+)\]:\s*(.*?)\s+-\s+(.*)$', line)
        if not m:
            if not line.strip():
                continue
            # Exactly one indented, non-record description line may follow a card.
            previous_is_header = pos > 0 and bool(re.match(
                r'^\s*\d+\s+\[[^]]+\]:\s*.*?\s+-\s+.*$', lines[pos-1]))
            if previous_is_header and line[:1].isspace() and not re.match(r'^\s*\d', line):
                continue
            malformed.append(f'line {pos + 1}: {line.strip()[:160]}')
            continue
        idx = int(m.group(1))
        if idx in seen_cards:
            malformed.append(f'line {pos + 1}: duplicate ALSA card index {idx}; omitted duplicate')
            continue
        seen_cards.add(idx)
        card_id, card_type, name = (s.strip() for s in m.groups()[1:])
        long_name = lines[pos+1].strip() if pos+1 < len(lines) and lines[pos+1].startswith(' ') else ''
        pcm_lines = ([s.strip() for s in pcm_text.splitlines() if
                      re.match(rf'^\s*0*{idx}-\d+:', s)] if pcm_text is not None else [])
        kinds = _device_inventory(device_text, idx) if device_text is not None else None
        def mapping_details(group):
            # A decoded subset is evidence of those entries, never evidence that
            # other mappings do not exist in an undecodable source.
            if kinds is None:
                return 'Source unavailable'
            decoded = '\n'.join(kinds[group])
            if not devices_complete:
                return ((f'Confirmed decoded entries (incomplete inventory):\n{decoded}')
                        if decoded else 'Not established (device mappings incomplete)')
            return decoded or 'None reported'
        pcm_count = len(pcm_lines) if pcm_complete else None
        # Native PCM playback/capture mappings repeat already-counted /proc/asound/pcm
        # devices. Control mappings are not extra PCM/MIDI/hwdep interfaces.
        # Count logical raw-MIDI devices, not the number of native mapping lines.
        # Multiple distinct native mapping IDs may name the same card/device.
        raw_midi_identities = set()
        if kinds is not None:
            for native_line in kinds['Raw MIDI']:
                match = re.search(r'\[\s*(\d+)\s*-\s*(\d+)\s*\]', native_line)
                if match:
                    raw_midi_identities.add((int(match.group(1)), int(match.group(2))))
        # Multiple native mapping identifiers can describe one logical hwdep
        # device. Preserve their source lines, but count each (card, device)
        # only once; hwdep and raw-MIDI remain separate device categories.
        hwdep_identities = set()
        if kinds is not None:
            for native_line in kinds['Hardware Dependent']:
                match = re.search(r'\[\s*(\d+)\s*-\s*(\d+)\s*\]', native_line)
                if match:
                    hwdep_identities.add((int(match.group(1)), int(match.group(2))))
        count = (pcm_count + len(raw_midi_identities) + len(hwdep_identities)
                 if devices_complete and pcm_count is not None else 'Not reported')
        driver = driver_by_index.get(idx)
        display_driver = driver or 'Not reported'
        sections = {
            'IDENTITY': {'Card Index': idx, 'ALSA ID': card_id, 'Short Name': name,
                         'Long Name': long_name or 'Not reported'},
            'DRIVER': {'Module': driver or 'Not reported', 'Reported Card Type': card_type or 'Not reported'},
            'DEVICES': {
                'PCM Devices': pcm_count if pcm_count is not None else 'Not reported (incomplete or unavailable PCM inventory)',
                'PCM Entries': '\n'.join(pcm_lines) if pcm_complete else 'Not completely decoded' if pcm_text is not None else 'Source unavailable',
                'Raw MIDI Interfaces': mapping_details('Raw MIDI'),
                'Hardware-dependent Interfaces': mapping_details('Hardware Dependent'),
                'PCM Native Mappings (already counted)': mapping_details('PCM Mappings'),
                'Control Mappings (excluded)': mapping_details('Control Mappings'),
                'Other Device Mappings (excluded)': mapping_details('Other'),
                'Count Scope': 'Distinct PCM device entries plus raw MIDI and hardware-dependent interfaces; PCM playback/capture mappings and control/other mappings are not added again.',
            },
        }
        records.append({'card': idx, 'id': card_id, 'name': name, 'driver': display_driver,
                        'devices': count, 'long_name': long_name, 'pcm_devices': pcm_count,
                        '_filter_values': [display_driver], '_sections': sections})
    if content.strip() and not records:
        return _snapshot([], str(path), 'Error', 'Unrecognized /proc/asound/cards content; cannot claim a successful empty inventory. ' + '; '.join(malformed[:8]),
                         sources=[str(path)], attempted=[str(p) for p, _ in inputs], failures=missing)
    note = 'ALSA card indices are temporary and do not identify physical output endpoints. Procfs paths are read sequentially, not atomically.'
    if missing:
        note += ' Supplementary sources unavailable: ' + ', '.join(missing) + '; device totals cannot be verified.'
    if modules is None:
        note += ' Module map unavailable: driver cannot be verified; card type remains separate metadata.'
    if malformed:
        note += f' Unrecognized card entries ({len(malformed)}): ' + '; '.join(malformed[:8])
    if missing:
        note += ' Read failures: ' + '; '.join(f'{p}: {_read_problem(p)}' for p, text in inputs[1:] if text is None)
    if supplementary_issues:
        note += ' Supplementary data was not completely decoded; related totals are not verified: ' + '; '.join(supplementary_issues[:12])
    failures = missing + malformed + supplementary_issues
    return _snapshot(records, str(path), 'Partial' if failures else 'Collected', note,
                     [str(p) for p, text in inputs if text is not None],
                     attempted=[str(p) for p, _ in inputs], failures=failures)


def _key_values(text):
    result = {}
    for line in text.splitlines():
        if ':' in line:
            key, value = line.split(':', 1)
            if key.strip():
                result[key.strip().lower().replace(' ', '_')] = value.strip()
    return result


def _substream_metadata(root, index, device, direction):
    suffix = 'p' if direction == 'Playback' else 'c'
    base = root / f'card{index}' / f'pcm{device}{suffix}'
    result, errors, read_sources, attempted = [], [], [], []
    try:
        paths = sorted(base.glob('sub[0-9]*'), key=lambda p: int(p.name[3:]))
    except (OSError, ValueError) as exc:
        paths = []
        errors.append(f'{base}: {exc}')
    shared_info_path = base / 'info'
    attempted.append(str(shared_info_path))
    shared_info = _read(shared_info_path)
    if shared_info is not None:
        read_sources.append(str(shared_info_path))
    for path in paths:
        details = {}
        for fname in ('info', 'status', 'hw_params', 'sw_params'):
            attempted.append(str(path / fname))
            content = _read(path / fname)
            if content is None and (path / fname).exists():
                errors.append(f'Cannot read {path / fname}')
            elif content is not None:
                read_sources.append(str(path / fname))
            details[fname] = content.strip() if content is not None else 'Not reported'
        status = _key_values(details['status'])
        hw = _key_values(details['hw_params'])
        sw = _key_values(details['sw_params'])
        state = status.get('state') or (details['status'].splitlines()[0] if details['status'] != 'Not reported' else 'Not reported')
        result.append({'substream': path.name, **details, 'state': state,
                       'pcm_info': shared_info.strip() if shared_info is not None else 'Not reported',
                       'status_fields': status, 'hw_fields': hw, 'sw_fields': sw})
    return result, errors, read_sources, attempted


def collect_pcm(root=ALSA_ROOT):
    root = Path(root)
    path = root / 'pcm'
    content = _read(path)
    if content is None:
        return _not_readable(path)
    records, errors, source_files, attempted = [], [], [str(path)], [str(path)]
    seen_devices = set()
    for line_number, line in enumerate(content.splitlines(), 1):
        if not line.strip():
            continue
        m = re.match(r'^\s*(\d+)-(\d+):\s*(.*)$', line)
        if not m:
            errors.append(f'{path}: unrecognized PCM entry on line {line_number}: {line.strip()[:160]}')
            continue
        idx, device = int(m.group(1)), int(m.group(2))
        parts = [part.strip() for part in m.group(3).split(' : ')]
        pcm_id, name = parts[0], parts[1] if len(parts) > 1 else parts[0]
        if not pcm_id or not re.search(r'\b(?:playback|capture)\s+\d+', line, re.I):
            errors.append(f'{path}: incomplete PCM entry on line {line_number}: {line.strip()[:160]}')
            continue
        device_key = (idx, device)
        if device_key in seen_devices:
            errors.append(f'{path}: duplicate PCM card/device identity {device_key} on line {line_number}; omitted duplicate')
            continue
        seen_devices.add(device_key)
        for direction, label in (('Playback', 'playback'), ('Capture', 'capture')):
            cm = re.search(rf'\b{label}\s+(\d+)', line, re.I)
            if not cm:
                continue
            count = int(cm.group(1))
            subs, errs, read_sources, sub_attempts = _substream_metadata(root, idx, device, direction)
            errors.extend(errs)
            source_files.extend(read_sources)
            attempted.extend(sub_attempts)
            if len(subs) != count:
                errors.append(f'{path}: card {idx} PCM {device} {direction}: '
                              f'{count} substream(s) reported but {len(subs)} exposed; '
                              'cannot establish parameters for every reported substream')
            states = sorted({s['state'] for s in subs if s['state'] != 'Not reported'})
            params = '\n\n'.join(
                f"{s['substream']}\n  PCM Info: {s['pcm_info']}\n  Substream Info: {s['info']}\n  State: {s['state']}\n  Status: {s['status']}\n"
                f"  Hardware Parameters: {s['hw_params']}\n  Software Parameters: {s['sw_params']}"
                for s in subs) or 'Not reported (no exposed substream directories)'
            structured = {s['substream']: {'State': s['state'],
                           'Format': s['hw_fields'].get('format', 'Not reported'),
                           'Rate': s['hw_fields'].get('rate', 'Not reported'),
                           'Channels': s['hw_fields'].get('channels', 'Not reported'),
                           'Buffer Size': s['hw_fields'].get('buffer_size', 'Not reported'),
                           'Period Size': s['hw_fields'].get('period_size', 'Not reported'),
                           'PCM Device Info': s['pcm_info'],
                           'Substream Info': s['info'],
                           'Hardware Pointer': s['status_fields'].get('hw_ptr', 'Not reported'),
                           'Runtime Delay': s['status_fields'].get('delay', 'Not reported')}
                          
                          for s in subs}
            records.append({'card': idx, 'device': device, 'name': name, 'direction': direction,
                            'substreams': count, 'state': ', '.join(states) if states else 'Not reported',
                            'pcm_id': pcm_id, '_filter_values': [direction], '_sections': {
                                'PCM': {'Card Index': idx, 'Device Index': device, 'PCM ID': pcm_id,
                                        'Name': name, 'Direction': direction},
                                'SUBSTREAMS': {'Reported Count': count, 'Exposed Substreams': len(subs),
                                               'Coverage': ('All reported substreams exposed' if len(subs) == count
                                                            else 'Partial: reported/exposed substream counts differ')},
                                'PARAMETERS': {'Normalized Substream Values': structured,
                                               'Original Procfs Report': params},
                                'RUNTIME': {'Per Substream': {s['substream']: {
                                'State': s['state'],
                                'Reported Timestamp (not elapsed)': s['status_fields'].get('tstamp', 'Not reported'),
                                'Trigger Timestamp': s['status_fields'].get('trigger_time', s['status_fields'].get('trigger_tstamp', 'Not reported')),
                                'Hardware Pointer': s['status_fields'].get('hw_ptr', 'Not reported'),
                                'Application Pointer': s['status_fields'].get('appl_ptr', 'Not reported'),
                                'Delay': s['status_fields'].get('delay', 'Not reported'),
                                'Available Frames': s['status_fields'].get('avail', 'Not reported'),
                                'Original Status': s['status']}
                                for s in subs},
                            'Notes': 'Timestamp is an observation time, not an elapsed duration; values are reported only when exposed.'}}})
    if content.strip() and not records:
        return _snapshot([], str(path), 'Error', 'Cannot establish a complete PCM inventory. ' + '; '.join(errors[:8]), sources=source_files, attempted=attempted, failures=errors)
    return _snapshot(records, str(path), 'Partial' if errors else 'Collected',
                     '; '.join(errors) if errors else 'Substream values are conditional on kernel/driver reporting. Procfs files are read sequentially, not atomically.',
                     sources=source_files, attempted=attempted, failures=errors)


def _seq_direction(flags):
    # ALSA port R (read from port) represents an output; W represents an input.
    readable, writable = 'R' in flags, 'W' in flags
    return 'Bidirectional' if readable and writable else 'Output' if readable else 'Input' if writable else 'Not reported'


def collect_midi(root=ALSA_ROOT):
    root = Path(root)
    devices_path, seq_path, queues_path = root / 'devices', root / 'seq' / 'clients', root / 'seq' / 'queues'
    devices, clients, queues = _read(devices_path), _read(seq_path), _read(queues_path)
    attempted = [str(devices_path), str(seq_path)]
    if queues_path.exists():
        attempted.append(str(queues_path))
    available = [str(p) for p, data in ((devices_path, devices), (seq_path, clients), (queues_path, queues)) if data is not None]
    if not available:
        state = _missing_state((devices_path, seq_path))
        return _snapshot([], f'{devices_path}; {seq_path}', state,
                         'Neither ALSA device inventory nor ALSA sequencer client inventory could be read. ' +
                         '; '.join(f'{p}: {_read_problem(p)}' for p in (devices_path, seq_path)),
                         sources=[], attempted=attempted, failures=attempted)
    errors = []
    if devices is None:
        errors.append(f'{devices_path}: {_read_problem(devices_path)}')
    else:
        errors.extend(_supplementary_issues(devices_path, devices, 'devices'))
    if clients is None and seq_path.parent.exists():
        errors.append(f'{seq_path}: {_read_problem(seq_path)}')
    if queues is None and queues_path.exists():
        errors.append(f'{queues_path}: {_read_problem(queues_path)}')
    records = []
    if devices is not None:
        # /proc/asound/devices enumerates *native mappings*, not one record per
        # logical raw-MIDI device.  Several native mapping numbers can refer to
        # the same card/device; identical mapping numbers cannot add a device.
        mappings_by_device = {}
        native_identities = {}
        rejected_by_device = {}
        for line_number, line in enumerate(devices.splitlines(), 1):
            if not re.search(r'raw\s+midi', line, re.I):
                continue
            match = re.fullmatch(
                r'\s*(\d+)\s*:\s*\[\s*(\d+)\s*-\s*(\d+)\s*\]\s*:\s*(.*?)\s*',
                line)
            if not match or not re.search(r'\braw\s+midi\b', match.group(4), re.I):
                errors.append(f'{devices_path}: unrecognized raw MIDI mapping on line {line_number}: {line.strip()[:160]}')
                continue
            native_id = int(match.group(1))
            device_key = (int(match.group(2)), int(match.group(3)))
            if native_id in native_identities:
                previous_device = native_identities[native_id]
                errors.append(f'{devices_path}: duplicate native mapping identity {native_id} on line {line_number}; rejected')
                rejected_by_device.setdefault(previous_device, []).append(f'Line {line_number}: {line.strip()}')
                if previous_device != device_key:
                    # Conflicting native IDs do not prove a second MIDI device.
                    # Retain the first observed association but flag ambiguity.
                    errors.append(f'{devices_path}: native mapping {native_id} conflicts: {previous_device} versus {device_key}')
                continue
            native_identities[native_id] = device_key
            mappings_by_device.setdefault(device_key, []).append((native_id, line.strip()))
        for (card, device), native_mappings in mappings_by_device.items():
            identity = f'{card}:{device}'
            extra = []
            base = root / f'card{card}'
            if base.is_dir():
                try:
                    for path in sorted(base.glob(f'midi{device}*')):
                        if path.is_file():
                            data = _read(path)
                            if data is None:
                                errors.append(f'{path}: not readable')
                            else:
                                extra.append(f'{path}: {data.strip()}')
                                available.append(str(path))
                except OSError as exc:
                    errors.append(f'{base}: {exc}')
            records.append({'client': identity, 'type': 'Raw MIDI', 'direction': 'Not reported',
                            'ports': 'Not reported', 'state': 'Not reported', '_filter_values': ['Raw MIDI'],
                            '_sections': {
                                'IDENTITY': {'ALSA Device': identity, 'Type': 'Raw MIDI'},
                                'PORTS': {'Reported Information': '\n'.join(extra) or 'Not reported'},
                                'SOURCE': {
                                    'Device Entry': native_mappings[0][1],
                                    'Native Mapping Identifiers': ', '.join(str(n) for n, _ in native_mappings),
                                    'Distinct Native Mappings': '\n'.join(line for _, line in native_mappings),
                                    'Rejected Duplicate Entries': ('\n'.join(rejected_by_device.get((card, device), []))
                                                                   or 'None'),
                                },
                            }})
    if clients is not None:
        current = None
        seen_clients = set()
        unattributed_ports = []
        for line_number, line in enumerate(clients.splitlines(), 1):
            # Any client declaration (even one with a missing/invalid ID or
            # separator) terminates the previous client's ownership.  The
            # procfs "Client info" heading is not a client declaration.
            is_declaration = bool(re.match(r'^\s*Client(?=\s|:|$)', line, re.I)) and not bool(
                re.fullmatch(r'\s*Client\s+info\s*:?\s*', line, re.I))
            match = (re.match(r'^\s*Client\s+(\d+)\s*:\s*(["\'])(.*?)\2\s*(.*)$', line, re.I)
                     if is_declaration else None)
            if is_declaration:
                current = None
                if not match:
                    errors.append(f'{seq_path}: malformed sequencer client on line {line_number}: {line.strip()[:160]}')
                    continue
            if match:
                client_id = int(match.group(1))
                if client_id in seen_clients:
                    current = None
                    errors.append(f'{seq_path}: duplicate sequencer client ID {client_id} on line {line_number}; ownership ambiguous')
                    continue
                seen_clients.add(client_id)
                current = {'client': f'{match.group(1)} — {match.group(3)}', 'type': 'Sequencer',
                           'direction': 'Not reported', 'ports': 0, 'state': 'Not reported',
                           '_filter_values': ['Sequencer'], '_port_lines': [], '_directions': set(), '_malformed_ports': [],
                           '_sections': {'IDENTITY': {'Client ID': match.group(1),
                                                     'Client Name': match.group(3),
                                                     'Client Type': match.group(4).strip() or 'Not reported'},
                                         'RUNTIME': {'State': 'Not reported (client type is not runtime state)'}}}
                records.append(current)
            elif current is not None:
                port = re.match(r'^\s*Port\s+(\d+)\s*:\s*["\'](.*?)["\']\s*\(([^)]*)\)', line, re.I)
                if port:
                    current['ports'] += 1
                    direction = _seq_direction(port.group(3))
                    current['_directions'].add(direction)
                    current['_port_lines'].append(f'Port {port.group(1)}: {port.group(2)}; flags {port.group(3)}; direction {direction}')
                elif re.match(r'^\s*Port\s+\d+\s*:', line, re.I):
                    errors.append(f'{seq_path}: malformed sequencer port on line {line_number}: {line.strip()[:160]}')
                    current['_malformed_ports'].append(line.strip())
                    current['_port_lines'].append(f'Unrecognized port declaration: {line.strip()}')
                elif re.search(r'connecting|connected|subscribers|queue|running|events', line, re.I):
                    current['_port_lines'].append(line.strip())
            elif re.match(r'^\s*Port\s+\d+\s*:', line, re.I):
                errors.append(f'{seq_path}: port declaration without a recognized client on line {line_number}: {line.strip()[:160]}')
                unattributed_ports.append(f'Line {line_number}: {line.strip()}')
        if unattributed_ports:
            records.append({'client': 'Unattributed sequencer ports', 'type': 'Unattributed Ports',
                            'direction': 'Not established', 'ports': 'Not established',
                            'state': 'Not reported', '_filter_values': ['Unattributed Ports'],
                            '_sections': {'IDENTITY': {'Client': 'Not established',
                                                       'Type': 'Unattributed sequencer port declarations'},
                                          'PORTS': {'Unattributed Declarations': '\n'.join(unattributed_ports),
                                                    'Ownership': 'No valid preceding client declaration'},
                                          'SOURCE': {'Path': str(seq_path)}}})
        for rec in records:
            if rec['type'] != 'Sequencer':
                continue
            dirs = rec.pop('_directions')
            rec['direction'] = ', '.join(sorted(dirs)) if dirs else 'Not reported'
            lines = rec.pop('_port_lines')
            malformed_ports = rec.pop('_malformed_ports')
            parsed_count = rec['ports']
            if malformed_ports:
                rec['ports'] = 'Not established (malformed port data)'
            rec['_sections']['PORTS'] = {
                'Port Count': rec['ports'], 'Successfully Parsed Ports': parsed_count,
                'Unrecognized Port Declarations': malformed_ports or 'None',
                'Reported Capabilities / Subscriptions': '\n'.join(lines) or 'Not reported'}
    if clients is not None:
        declared_clients = len(re.findall(r'^\s*Client\s+\d+\s*:', clients, re.M | re.I))
        decoded_clients = sum(r['type'] == 'Sequencer' for r in records)
        if declared_clients > decoded_clients:
            errors.append(f'{seq_path}: recognized {decoded_clients} of {declared_clients} declared sequencer clients')
        if clients.strip() and declared_clients == 0 and not re.search(
                r'(?i)(client\s+info|cur\s+clients\s*:\s*0|no\s+clients)', clients):
            errors.append(f'{seq_path}: unrecognized nonempty sequencer content; no empty-result claim')
    if queues is not None:
        queue_lines = [line.strip() for line in queues.splitlines() if line.strip()]
        matched_lines = set()
        for rec in records:
            if rec['type'] != 'Sequencer':
                continue
            client_id = rec['_sections']['IDENTITY']['Client ID']
            matches = [line for line in queue_lines if
                       re.search(rf'(?i)\b(?:owner|client)\s*[:=]\s*{re.escape(client_id)}\b', line)]
            matched_lines.update(matches)
            rec['_sections']['RUNTIME']['Reported Queues for Client'] = '\n'.join(matches) if matches else 'None attributable from queue inventory'
            rec['_sections']['RUNTIME']['Queue Inventory Source'] = str(queues_path)
            rec['_sections']['RUNTIME']['Queue Attribution Note'] = 'Only owner/client identifiers explicitly present in queue text are matched; unassigned lines are retained separately.'
        unmatched = [line for line in queue_lines if line not in matched_lines]
        if unmatched:
            # Expose reported but unattributed queue text instead of pretending it
            # belongs to a client; a queue header is not an ownership assertion.
            records.append({'client': 'Unattributed queue information', 'type': 'Sequencer Queue',
                            'direction': 'Not reported', 'ports': 'Not reported',
                            'state': 'Not reported', '_filter_values': ['Sequencer Queue'],
                            '_sections': {'IDENTITY': {'Type': 'Unattributed sequencer queue report',
                                                        'Client': 'Not established'},
                                          'RUNTIME': {'Unattributed Queue Lines': '\n'.join(unmatched),
                                                      'Attribution': 'Not established from explicit owner/client identifiers'},
                                          'SOURCE': {'Path': str(queues_path)}}})
    note = 'ALSA sequencer may be absent on supported installations; no MIDI device is opened. Procfs reads are sequential, not atomic.'
    if queues is not None:
        note += ' Sequencer queues were read separately; unmatched queues are not attributed to any client.'
    if errors:
        note += ' Incomplete/unrecognized inputs: ' + '; '.join(errors)
    state = 'Partial' if errors and records else 'Error' if errors and clients is not None and         'unrecognized' in ' '.join(errors) else 'Partial' if errors else 'Collected'
    return _snapshot(records, f'{devices_path}; {seq_path}', state, note, available,
                     attempted=attempted,
                     failures=[x for x in attempted if x not in available] + errors)
