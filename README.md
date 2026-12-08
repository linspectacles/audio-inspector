# Audio Inspector

**Expose. Explore. Explain.**

Audio Inspector is a standalone, read-only LinSpectacles applet for inspecting the Linux audio subsystem: kernel ALSA cards, PCM and MIDI interfaces, and the current user's PipeWire or native PulseAudio audio devices, endpoints, streams and routing.

Current release: **0.1.1**

Repository: <https://github.com/linspectacles/audio-inspector>

<p align="center">
  <a href="https://github.com/linspectacles/linspectacles/blob/main/screenshots/applets/audio-inspector.png">
    <img
      src="https://raw.githubusercontent.com/linspectacles/linspectacles/main/screenshots/applets/audio-inspector.png"
      alt="Audio Inspector screenshot"
      width="900"
    >
  </a>
</p>

## Overview

The applet answers: **what audio hardware, devices, streams and routing relationships does Linux currently expose, and what state do those sources report?**

## Highlights

| View | Contents | Filter |
| --- | --- | --- |
| **ALSA Cards** | Kernel sound-card identities, reported driver/module and device counts | Driver |
| **PCM Devices** | Playback/capture PCM interfaces and substream state/parameters when exposed | Direction |
| **MIDI & Sequencer** | ALSA raw MIDI devices, sequencer clients and ports when available | Type |
| **Audio Devices** | PipeWire Device objects or native PulseAudio sound cards | Backend |
| **Sinks & Sources** | User-session playback/capture endpoints, defaults and formats | Type |
| **Streams** | Application playback and capture streams, associated clients and targets | Direction |
| **Links** | PipeWire port/node graph links; explicitly unsupported on native PulseAudio | State |

ALSA cards are **not** the same thing as userspace sound endpoints. A source marked as a monitor is not necessarily a microphone. A stream's presence is not proof of audible playback or microphone recording. No inference is made from unrelated human-readable names.

## Data sources and acquisition

- **ALSA:** `/proc/asound/cards`, `modules`, `devices`, `pcm`, available `seq/clients` and `seq/queues`, plus read-only per-card PCM `info` and substream files such as `info`, `status`, `hw_params` and `sw_params`.
- **PipeWire (preferred):** one structured `pw-dump` JSON graph containing Device, Node, Port, Link and Metadata objects. The four userspace views share the captured graph; WirePlumber is *not* required.
- **Native PulseAudio fallback:** `pactl info` and `pactl --format=json list` for cards, sinks, sources, clients, sink inputs and source outputs. The inspector requires a corroborated running current-user daemon and registered Unix socket before connecting; `PULSE_NOAUTOSPAWN=1` is also set. Nonlocal/custom servers that cannot be verified are deliberately not queried. A PipeWire PulseAudio compatibility server is not counted as a separate native audio server.

The first view collects only ALSA card data. Selecting an uncollected view acquires its required snapshot; switching back reuses the collected data. **Refresh List** updates the active ALSA view or the shared userspace graph, with slow acquisition executed off the GUI thread. Previous results are cleared while a replacement acquisition is pending. There is no background polling, subscription, daemon, audio sampling, or session-wide hidden scanning; only explicitly requested snapshot acquisition uses a temporary worker.

Metadata Details and every export report provider, attempted and successfully read/executed sources (and failures), dataset state and acquisition timestamps. Native PulseAudio uses sequential requests and therefore reports per-query timestamps rather than claiming one atomic snapshot. **Collected**, **Empty**, **Unavailable**, **Unsupported**, **Partial**, **Restricted** (where determinable) and **Error** are not interchangeable: missing or failed sources are never presented as successfully empty data.

## Interface

Audio Inspector uses the LinSpectacles inventory and Metadata Details interface, with per-view search/filter and columns, sortable inventory, Metadata Details, split orientation and the bottom status surface.

**Options...** contains exactly **Appearance**, **Sources**, **Export**, and **About**. Export supports **Plain Text**, **CSV**, **JSON**, and **Markdown**, optionally including Metadata Details, using only datasets already collected in the session. An unopened view is marked *Not Collected* rather than scanned in secret. Provider, collection status, timestamps and limitations are mandatory in exports even without optional Metadata Details.

## Read-only and scope boundaries

Audio Inspector runs as the **ordinary user**. There is **no privileged helper**. Some application and process names can appear in session data, so export is user-initiated.

The applet does not open or reserve PCM devices, play test audio, capture microphone audio, change ALSA controls, modify volume/mute/profiles/defaults/routing, spawn an audio server, or trace the system.

### Correctness and availability

- When `/proc/asound/cards` consists solely of the kernel’s `--- no soundcards ---` marker, **ALSA Cards** reports **Empty** without consulting supplementary files; missing supplementary data does not turn a confirmed empty card inventory into **Partial**. Contradictory or unrecognised card-list content is not classified as successfully empty. This says nothing about userspace audio-server availability.
- The ALSA card **Devices** total counts reported PCM device entries plus distinct raw MIDI and hardware-dependent interfaces (each counted once per card/device identity even when multiple native mappings refer to it). It does **not** double-count native PCM playback/capture mappings or include controls and unrelated mappings. If the required PCM/device inventory is missing, the total is **Not reported** and the snapshot **Partial**; an unavailable module map also produces **Partial**.
- An unreported driver, endpoint default, profile, audio format, port direction or stream state is **Not reported**, never inferred from a friendly name or a corked Boolean.
- Real PipeWire Link objects establish graph associations, **not** audible output. Only links explicitly reporting the **active** state establish observed *active direct* stream-to-endpoint connections. Errored, paused, unlinked or otherwise inactive links remain visible with their original state but are **not** called connected endpoints. Connections through intermediate processing nodes are **not** inferred to establish a final destination. Explicit Format parameters are distinguished from configuration properties, and active routes are named only when their reported index matches an advertised route. A native PulseAudio server provides no corresponding link graph; that view is **Unsupported**.
- Duplicate PipeWire graph object IDs are rejected as invalid snapshots rather than silently overwriting previously reported objects. PipeWire defaults are resolved only from the named **default** Metadata store. A different store cannot overwrite the actual default; conflicting claims within the default store are reported as **Partial**, not arbitrarily assigned.
- Mixed valid/malformed or duplicate-identity ALSA card or PCM records are reported as **Partial**, and wholly unrecognised records as **Error**; malformed supplementary PCM, module and device mappings also make Cards **Partial** with unverified totals rather than false zeroes. Malformed sequencer port declarations are recorded as **Partial** with an unverified port count. A malformed/duplicate sequencer client declaration clears ownership context: subsequent port lines remain explicitly unattributed until a valid client appears. Data are not silently discarded as a complete inventory. ALSA `EACCES`/`EPERM` errors are **Restricted**, genuine I/O/parse failures are **Error**, and missing interfaces are **Unavailable**. PCM reported-versus-exposed substream count discrepancies are explicitly **Partial**.
- Raw-MIDI inventory uses one row per ALSA (card, device) identity. Distinct native mapping identifiers for the same device remain in Metadata Details; duplicate native mappings are rejected and reported as **Partial** rather than counted as additional devices.
- Sequencer queue entries that cannot be linked to a client using explicit reported ownership identifiers remain visible as **unattributed queue information**; the inspector never invents their client ownership.
- Native PulseAudio default/stream/endpoint facts may change between sequential `pactl` calls; the export lists executed commands and per-command acquisition times. Individual JSON records without valid runtime identifiers (and cards/endpoints without names), including non-object members alongside valid objects, are rejected with explicit **Partial** or **Error** states rather than fabricated inventory rows; valid neighbours are retained. Duplicate indices are not silently accepted.
- In environments where the running audio daemon and registered Unix socket cannot be corroborated, the applet declines to connect to reduce implicit service-activation risk. This may limit inspection in containers and restricted sessions. When daemon file-descriptor visibility is restricted, the fallback uses running-daemon and kernel socket-registry corroboration; **it cannot guarantee that service activation is impossible** in every Linux environment.

## Useful keyboard shortcuts

| Command | Shortcut |
| --- | --- |
| Toggle Metadata Details | `F3` |
| Toggle Horizontal / Vertical details layout | `Ctrl+L` |
| Refresh List | `Shift+F5` |
| Options | `Ctrl+/` |

## Running from source

The graphical frontend requires **Python 3 and PyQt6**. ALSA-only views work without PipeWire/PulseAudio. To inspect the current user's audio session, `pw-dump` (PipeWire) or `pactl` (native PulseAudio) must be installed and an audio server must already be accessible.

The standalone launcher imports the `linspectacles_audio_inspector` package. If your extracted source folder has a different name (for example, `audio-inspector-main` after downloading from GitHub), rename it to `linspectacles_audio_inspector` first. Run the following commands from its parent directory:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install PyQt6
python3 linspectacles_audio_inspector/standalone.py
```

## LinSpectacles Hub

The applet runs independently and can also be installed through **[LinSpectacles Hub](https://github.com/linspectacles/linspectacles-hub)**. For portable installation open Hub **Configuration... → Applets** and add the applet ZIP. System-managed packages remain handled by the package manager.

## Source layout and LinSpectacles integration

```text
linspectacles_audio_inspector/
├── __init__.py
├── applet.json
├── LICENSE
├── README.md
├── standalone.py
├── audio_inspector/
│   ├── __init__.py
│   ├── _support.py
│   ├── alsa_data.py
│   ├── applet.py
│   ├── icon.png
│   ├── pipewire_data.py
│   ├── pulseaudio_data.py
│   └── tests/
│       ├── test_corrective_004.py
│       ├── test_corrective_005.py
│       ├── test_corrective_006.py
│       ├── test_corrective_007.py
│       ├── test_corrective_008.py
│       ├── test_corrective_009.py
│       ├── test_corrective_010.py
│       ├── test_original_002.py
│       └── test_reaudit_003.py
└── qa/
    ├── qt_acceptance_004.py
    ├── qt_acceptance_005.py
    └── qt_acceptance_006.py
```

### Source tests

Regression checks (including adversarial malformed-record and link-state cases plus a worker-to-UI delivery contract using signal doubles) run with `python3 -m unittest discover -s linspectacles_audio_inspector/audio_inspector/tests -v` from the parent directory. On a Fedora system with PyQt6, run all three optional real-worker/Qt-widget acceptance harnesses using `QT_QPA_PLATFORM=offscreen python3 linspectacles_audio_inspector/qa/qt_acceptance_004.py` and `QT_QPA_PLATFORM=offscreen python3 linspectacles_audio_inspector/qa/qt_acceptance_005.py` and `QT_QPA_PLATFORM=offscreen python3 linspectacles_audio_inspector/qa/qt_acceptance_006.py`. The Qt harness uses fixture collectors and does not access real audio servers; **live Fedora audio-session and Hub integration tests remain separate, required acceptance checks**.

The root `create_applet` factory and standalone launcher are kept separate from the nested implementation. `applet.json` provides the Hub integration entrypoint.

## Configuration

Audio Inspector retains Metadata Details visibility and layout and per-view hidden-column preferences.

## Scope

Audio Inspector inspects kernel ALSA evidence and the accessible user audio session, not other users' session streams. Driver and PCI/USB topology inspection remains with [Kernel Modules](https://github.com/linspectacles/kernel-modules) and [Hardware Topology](https://github.com/linspectacles/hardware-topology).

## License

Copyright © 2026 [brunonlinespace](https://github.com/brunonlinespace). GNU General Public License v3.0 or later. See [`LICENSE`](LICENSE).

## Links

- LinSpectacles organisation: <https://github.com/linspectacles/>
- LinSpectacles Hub: <https://github.com/linspectacles/linspectacles-hub>
- LinSpectacles Fedora COPR: <https://copr.fedorainfracloud.org/coprs/brunonlinespace/linspectacles/>
- Repository: <https://github.com/linspectacles/audio-inspector>
- Issues: <https://github.com/linspectacles/audio-inspector/issues>

<p align="center">
  <a href="https://github.com/linspectacles/audio-inspector">
    <img
      src="audio_inspector/icon.png"
      alt="Audio Inspector"
      width="256"
    >
  </a>
</p>
