# pnet eRPC/NCP Wi-Fi pytest suite

Host: nRF54LM20 (Zephyr, `pnet` shell) · NCP: RA6W2 over eRPC. Runs on the Twister pytest
harness (`twister_harness`). Test ids (`@pytest.mark.scope_id("TCP-001")`) match the
**Test Scope** workbook (`pnet_automation_test_scope.xlsx`).

For cloning, PC and board setup, the testbed, broker, and per-group commands,
see the separate [setup guide](SETUP.md).

## Layout

```
conftest.py            fixtures: pnet → initialized → online, peers, board_guard, known issues, requires()
pytest.ini             markers, --dut-scope=session, logging, junit
testbed.example.yaml   bench config → copy to testbed.local.yaml (not committed)
known_issues.yaml      scope ids expected to fail on this FW → strict xfail
testcase.yaml.example  running the same suite through `west twister`
pnet_lib/
  config.py            YAML + CLI + env config (CLI > env > YAML > default)
  shell.py             UART transport: marker sync, fatal-log scan, recovery, reboot wait
  client.py            typed `Pnet` client: one method per pnet command, board state tracking
  servers.py           host TCP/UDP peers (port base+N per socket id; echo/silent/push/FIN/RST/refuse)
  mqtt_peer.py         host MQTT client (paho) to verify publishes / publish to the DUT
tests/
  test_01_bringup.py      BU    smoke
  test_02_wifi.py         WIFI  functional
  test_03_dns.py          DNS   functional
  test_04_tcp.py          TCP   functional
  test_05_multisocket.py  SOCK  functional (3 usable sockets)
  test_06_udp.py          UDP   functional
  test_07_mqtt.py         MQTT  functional
  test_08_powersave.py    PS    power
  test_10_perf.py         PERF  perf (zperf ↔ iperf 2)
  test_11_mqtt_extended.py MQTT TLS/port selection, invalid host/port/QoS, payload content and limits, QoS 1 ack, keepalive
  test_12_negative.py     NEG   negative
  test_13_recovery.py     REC   recovery
  test_14_stress.py       STR   stress
  test_15_soak.py         SOAK  soak
  test_16_fw_runner.py    RUN   firmware test_run / test_run_all
  test_17_multisocket_extended.py SOCK  4-slot capacity, id validation, isolation, mixed TCP/UDP/MQTT, link loss, PS+DNS
  test_99_disruptive.py   reset / host-reset / assert (runs last)
```

## What changed vs. the first sample file

| Sample | Now |
|---|---|
| One file, tests ordered by hand | One module per category + markers; order no longer matters |
| Session fixtures return a cached "online" shell | `initialized` / `online` re-check `pnet.state` before every test and redo init/connect when needed |
| `clear_buffer()` drops lines between commands | Lines are drained and scanned; `ASSERTION FAIL`, faults, unexpected `Booting Zephyr` fail the test that caused them |
| Marker regex also matches the echoed command | `(?<!echo )PNET…` only matches the real output line |
| Timeout → every later test skipped | `board_guard` resyncs the shell, else `pnet reset` + lazy re-init; only that test fails |
| Commented-out failing tests | `known_issues.yaml` → strict xfail; XPASS tells you FW fixed it |
| Commented-out "needs server" tests | Suite runs its own TCP/UDP peers; server-side receive is asserted |
| Operator pushes RX data by hand | `peer.tcp[n].push(...)` |
| env vars only (`PNET_SSID`...) | Testbed YAML + CLI (`--wifi-ssid`, `--peer-ip`, ... same names as the old suite) + env |
| `dns_host()` default was a pasted markdown link | `dns.host` (default `example.com`) |
| 1 s sleep after every test | Removed; remaining waits are config values |
| No cleanup between tests | After each test: close tracked sockets / UDP / MQTT, `ps 0`, `iface_up` |
| — | UART tail attached to failing tests; metrics via `record_property` in the junit XML |

## Setup

Follow [SETUP.md](SETUP.md) for the Windows prerequisites, existing firmware
build, Wi-Fi and IP settings, Mosquitto, and hardware runner configuration.

## Running

```bat
cd <suite>
python -m pytest --twister-harness --device-type=hardware --device-serial=COM25 ^
  --platform=nrf54lm20dk/nrf54lm20a/cpuapp --build-dir=<path>\build_pnet ^
  --testbed=testbed.local.yaml -m smoke
```

Write `--testbed=FILE` with `=`. Written as two words, pytest treats the file path as a test path
before the option exists, and then cannot find `pytest.ini`.

Common selections:

| Goal | Add |
|---|---|
| CI per build | `-m smoke` |
| Nightly functional | `-m "not soak and not stress and not disruptive"` |
| One category | `tests/test_05_multisocket.py` or `-m power` |
| One scenario | `-k TCP-001` won't work (ids are markers); use the node: `tests/test_04_tcp.py::test_tcp_lifecycle` |
| Stress / soak | `-m stress --stress-cycles=1000`, `-m soak --soak-duration-s=86400` |
| Report | `--junitxml=results.xml` (metrics + scope_id in properties) |

For direct `python -m pytest` runs with plugin autoload enabled, don't add
`-p twister_harness.plugin`; pytest already loads it from its package entry point.

### Running Wi-Fi tests with multiple APs (PowerShell)

From `zephyr_wifi_examples\pnet_shell\pnet_pytest`, copy
[`testbed.example.yaml`](./testbed.example.yaml) to `testbed.mercusys.local.yaml` beside
[`run-wifi.ps1`](./run-wifi.ps1). Edit your copy, not the example. The filename is the
runner default even for non-Mercusys APs. For a different bench name, save it as
`testbed.<bench>.local.yaml` and pass it with `-Testbed`. Do not commit the local file.

```powershell
Copy-Item .\testbed.example.yaml .\testbed.mercusys.local.yaml
```

Fill in these settings before running:

| YAML fields | What to enter |
| --- | --- |
| `name` | A label for your bench, shown in the pytest header. |
| `wifi.ssid`, `wifi.psk`, `wifi.bssid` | The exact, case-sensitive primary secured SSID, quoted passphrase, and radio BSSID. The BSSID is needed for the primary WIFI-003 case. |
| `wifi.secondary.ssid`, `wifi.secondary.psk`, `wifi.secondary.bssid` | A second secured network (e.g. 5 GHz). Leave it blank if unavailable. The BSSID is needed for the secondary WIFI-003 case; WIFI-005 needs an eight-byte passphrase for this profile. |
| `wifi.open_ssid`, `wifi.open_bssid` | A genuinely open network; no password. WIFI-004 requires both values. |
| `dns.host` | An IPv4 hostname resolvable from the APs tested for DNS; defaults to `example.com`. |
| `peer.ip` | Only needed for TCP/UDP/throughput tests when automatic detection is unsuitable. Use the PC IPv4 reachable by the DUT. |

Use the AP radio's BSSID in `aa:bb:cc:dd:ee:ff` format, not the DUT's MAC. Then run:

```powershell
.\run-wifi.ps1 -CollectOnly
.\run-wifi.ps1 -SerialPort COM25
.\run-wifi.ps1 -SerialPort COM25 -Filter test_connect_configured_ap
```

Replace `COM25` with the DUT shell port. The script uses the workspace's `.venv-zephyr`
and `zephyr_wifi_examples\build`. It explicitly loads the Twister plugin, so it also
works when pytest plugin autoload is disabled. Use `-Testbed` to select a different YAML file.

No credential environment variables are needed if the PSKs are in the private YAML.
To keep PSKs out of YAML instead, set `PNET_PSK` for the primary and `PNET_SECONDARY_PSK`
for the secondary. Existing `PNET_SSID`, `PNET_PSK`, and `PNET_BSSID` still override the
primary YAML fields, so clear old values when switching to the YAML:

```powershell
Remove-Item Env:PNET_SSID, Env:PNET_PSK, Env:PNET_BSSID, Env:PNET_SECONDARY_PSK -ErrorAction SilentlyContinue
```

For direct pytest runs, also pass `--testbed=.\testbed.mercusys.local.yaml` from this
directory (or use an absolute path). Alternate-profile tests tear down their link
before the next test.

WIFI-002 checks association and IP for the configured profiles, not negotiated security.
WIFI-005 covers only the eight-byte PSK case here. Channel/bandwidth validation, a second AP
vendor, DHCP renewal evidence, AP event control, and RF attenuation still need separate setup.

## Skips: `requires(...)`

A test is skipped with the reason when the testbed lacks something:
`wifi`, `tcp_peer`, `local_peer` (server-side control: push/close/RST), `bssid`, `open_network`,
`mqtt`, `mqtt_tls`, `host_mqtt` (paho installed), `iperf`, and any lab capability listed under
`capabilities:` (`ap_control`, `ppk2`, `ncp_reset`, `allow_assert`).

## MQTT tests

Set `mqtt.host` in `testbed.local.yaml` to the broker's LAN address reachable from the board,
`mqtt.port` to its plain listener (usually 1883), and `mqtt.tls_port` to 8883 when the broker has a
TLS listener there. Install `paho-mqtt` on the test host for publish/subscribe delivery checks.
The firmware selects TLS by port 8883 but currently does not verify the broker certificate; TLS
tests therefore check transport and message delivery, not CA trust.

Set `mqtt.broker_auto_start: true` (with `mosquitto_path` and `broker_conf`) and the suite starts and
stops Mosquitto itself. Other MQTT testbed options:

- `cleanup_disconnect: false` keeps the MQTT session open between tests, like a manual session; the
  next `mqtt_connect` replaces it.
- `reboot_after_disconnect: true` reboots the board before the test that follows an explicit
  `pnet mqtt_disconnect`.
- Tests marked `long_running` (keepalive idle, power-save idle, Wi-Fi reconnect, 3 s and 5 s publish
  intervals) are skipped unless you add `--run-long`.

Flashing needs `west` and `nrfutil` on PATH and, for this bench,
`--runner=nrfutil --device-id=<J-Link serial>`.

Run the core MQTT tests with the helper script (opens no extra setup; it clears stale `PNET_*`
overrides, then runs `pnet init` -> `pnet connect` -> the MQTT tests):

```bat
powershell -ExecutionPolicy Bypass -File run_mqtt_tests.ps1
powershell -ExecutionPolicy Bypass -File run_mqtt_tests.ps1 tests\test_07_mqtt.py -k round_trip
powershell -ExecutionPolicy Bypass -File run_mqtt_tests.ps1 --run-long
```

Or call pytest directly:

```bat
python -m pytest --twister-harness --device-type=hardware --device-serial=COM25 ^
  --platform=nrf54lm20dk/nrf54lm20a/cpuapp --build-dir=<path>\build_pnet ^
  --testbed=testbed.local.yaml tests/test_07_mqtt.py tests/test_11_mqtt_extended.py
```

## Known issues

`known_issues.yaml` maps a scope id (optionally `ID[param]`) to a reason. Those tests run as
**strict xfail**: still FAIL → reported as xfail; start passing → XPASS fails the run so you
remove the entry. Use `strict: false` for flaky ones, `run: false` for ones that hang the board.
Keep one file per firmware line if needed (`--known-issues=known_issues_0.4.6.yaml`).

## Adding a test

```python
@pytest.mark.scope_id('TCP-012')              # id from the workbook
@pytest.mark.requires('local_peer')
def test_slow_reader(online, peer, tcp_addr):
    peer.tcp[0].set_mode('slow_reader')
    online.tcp_connect(*tcp_addr(0))
    ...
```

Use `online` / `initialized` / `pnet` for the state you need, the `Pnet` methods instead of raw
strings, and `token()` for unique payloads (payloads must be one shell token, `[A-Za-z0-9_.:-]`).
Anything you open via `Pnet` is closed automatically after the test.

## Verified so far

- The whole suite was run against a **simulated board** (fake DUT with real sockets to the local
  peers): 208 tests collect; flows, fixtures, cleanup, known-issue xfail, skips, timeout recovery,
  fatal-log detection, reset/re-init and soak parsing behave as intended.
- MQTT and extended multisocket cases have also been run on hardware. Results
  depend on the firmware and testbed; some cases have failed or been skipped.
  Check these when adapting the suite to another setup:
  - `pnet` help parsing (`subcommands()`) against the real help text
  - async DNS: A-record lines before or after `DNS resolve complete` (both are handled)
  - error wording for negative tests (they assert "no success line + shell alive", not a message)
  - `zperf` summary format (`parse_zperf_rate`)
  - that `DeviceAdapter.readlines()` exists in your twister_harness version (it falls back to
    `clear_buffer()` if not, losing fatal-scan between commands)

BU-005 is covered by `tests/test_01_bringup.py`. It deliberately reboots the DUT, checks explicit
pre-init errors for connect, sync DNS, TCP connect, and power save, then verifies init and a
firmware version query. It needs no AP or peer server.

## Not implemented yet (by scope id)

Need lab equipment / fixtures: WIFI-007/008/010/011/012/013/016, DNS-010, REC-001/002/005/006/007,
SOAK-002, PWR-001..004, BU-007.
Need firmware support: MQTT-003/004/011, PS-014/015, CONC-002/003/007.
Straightforward next additions: DNS-004, TCP-005/012/013, SOCK-008/011, UDP-004/005,
MQTT-008/012/016/019, PS-004/012, PERF-002/006, STR-002/006..009, SOAK-003..005, RUN-003,
CONC-004/005 (separate multi_threaded_app image).
