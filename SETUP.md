# PNET pytest setup and running guide

This guide is for the Windows test PC, an nRF54LM20 DK running `pnet_shell`,
and the RA6W2 Wi-Fi NCP. It applies to the updated suite; the GitHub `main`
branch must first receive those updates.

## 1. Prepare the bench

- Connect the board by USB and note its COM port and J-Link device ID.
- Put the PC and board on the same Wi-Fi network. The board must be able to
  reach the PC; a guest network or client isolation can block traffic.
- Install Git, Python, the Zephyr development environment and SDK, `west`,
  `nrfutil`, and Mosquitto. Use a compatible Zephyr workspace and a built
  `pnet_shell` image; this test repository does not include that firmware.
- Close any serial monitor on the board's COM port before pytest runs.

## 2. Clone and configure the runner

In normal PowerShell, choose a directory for the test repository:

```powershell
git clone --branch main https://github.com/Athulya-Sivaraj/Zephyr_Dev.git
cd .\Zephyr_Dev\pnet_pytest
```

In `run_mqtt_tests.ps1`, change `$workspace` to your Zephyr workspace root,
for example `C:\work\zephyr_workspace`. The script expects:

```text
<workspace>\zephyr
<workspace>\.venv\Scripts\python.exe
<workspace>\zephyr_wifi_examples\build
```

The last directory must contain the existing `pnet_shell` build. If the build
is elsewhere, also change the script's `--build-dir` argument. The script
defaults to COM25 and device ID 1051899880; pass your own values with `-Port`
and `-DeviceId`. Its board platform and `nrfutil` runner are for the DK above;
adapt them for another board. The hardware harness may flash the build.

The workspace environment must have pytest, PyYAML, paho-mqtt and the
`pytest-twister-harness` plugin. If they are missing, install them in that
workspace's virtual environment:

```powershell
$workspace = "C:\work\zephyr_workspace"  # replace with your workspace root
& "$workspace\.venv\Scripts\python.exe" -m pip install pyyaml paho-mqtt
& "$workspace\.venv\Scripts\python.exe" -m pip install -e "$workspace\zephyr\scripts\pylib\pytest-twister-harness"
```

## 3. Configure the local testbed

From `Zephyr_Dev\pnet_pytest`:

```powershell
if (-not (Test-Path .\testbed.local.yaml)) {
    Copy-Item .\testbed.example.yaml .\testbed.local.yaml
}
ipconfig
notepad .\testbed.local.yaml
```

Find the **PC's Wi-Fi IPv4 address** in `ipconfig`. For example, if it is
`192.168.1.100`, configure:

```yaml
wifi:
  ssid: "your-wifi-ssid"
  psk: ""

peer:
  mode: local
  ip: "192.168.1.100"  # this PC; alternatively leave empty for auto-detection

mqtt:
  host: "192.168.1.100"  # broker address; this PC when Mosquitto runs here
  port: 1883
  tls_port: 8883          # use 0 if no TLS listener is configured
  verify_with_host_client: true
  broker_auto_start: false
```

Edit the existing sections in the copied file; do not duplicate them. If
Mosquitto runs on another machine, `mqtt.host` is that machine's reachable
address, while `peer.ip` remains the test PC's address. The local peers use
TCP ports 10001-10004 and UDP ports 10101-10104 by default. Allow the
workspace's `python.exe` through Windows Firewall if needed.

Enter the Wi-Fi password into the current PowerShell session, not the YAML:

```powershell
$securePsk = Read-Host "Wi-Fi password" -AsSecureString
$env:PNET_PSK = [System.Net.NetworkCredential]::new('', $securePsk).Password
```

Keep `testbed.local.yaml`, passwords, keys and certificates out of Git.
The current runner clears other `PNET_*` overrides and prints their values;
put the SSID and IP addresses in the local YAML instead. Always set `PNET_PSK`:
the current runner otherwise falls back to a hard-coded password.

## 4. Start and check the MQTT broker

For MQTT and the mixed TCP/UDP/MQTT test, start Mosquitto in a separate
PowerShell window using your own broker configuration:

```powershell
& "C:\Program Files\mosquitto\mosquitto.exe" -c "C:\mqtt-test\mosquitto.conf" -v
```

Replace the executable and configuration paths as needed. Configure the
broker to accept connections on its LAN address, with plain MQTT on 1883.
For TLS tests, also configure a TLS listener on 8883 and provide its
certificate and key. Use a dedicated test network and keep private keys
outside the repository. The current firmware does **not** validate the
broker certificate, so successful TLS tests do not establish trust.

If a Mosquitto service already owns a port, do not start a second broker on
the same port. Coordinate with its owner; either use that broker if it has
the required listeners and is reachable, or stop it with permission and start
the test broker. A listener on `127.0.0.1` alone is not reachable by the board.
With `broker_auto_start: false`, start the broker yourself before the tests.

Check the plain listener from the test PC, substituting the broker IP:

```powershell
Test-NetConnection 192.168.1.100 -Port 1883
```

`TcpTestSucceeded` should be `True`. Also ensure the board can reach the PC;
the PC-side check alone does not prove that. Leave the broker window open.

## 5. Run test groups

Run these commands from `Zephyr_Dev\pnet_pytest` in the same PowerShell
session where `PNET_PSK` was set. Add `-Port COMxx -DeviceId <J-Link-ID>`
after the script name if your board differs from the defaults.
`--run-long` includes long-running cases; omit it for a shorter run.

**MQTT basic and extended:**

```powershell
powershell -ExecutionPolicy Bypass -File .\run_mqtt_tests.ps1 tests\test_07_mqtt.py tests\test_11_mqtt_extended.py --run-long
```

**Multisocket basic and extended:**

```powershell
powershell -ExecutionPolicy Bypass -File .\run_mqtt_tests.ps1 tests\test_05_multisocket.py tests\test_17_multisocket_extended.py --run-long
```

The extended multisocket file includes an MQTT case. To exclude it:

```powershell
powershell -ExecutionPolicy Bypass -File .\run_mqtt_tests.ps1 tests\test_05_multisocket.py tests\test_17_multisocket_extended.py --run-long -k "not mqtt"
```

**TCP:**

```powershell
powershell -ExecutionPolicy Bypass -File .\run_mqtt_tests.ps1 tests\test_04_tcp.py --run-long
```

**UDP:**

```powershell
powershell -ExecutionPolicy Bypass -File .\run_mqtt_tests.ps1 tests\test_06_udp.py --run-long
```

**All four groups together:**

```powershell
powershell -ExecutionPolicy Bypass -File .\run_mqtt_tests.ps1 tests\test_04_tcp.py tests\test_05_multisocket.py tests\test_06_udp.py tests\test_07_mqtt.py tests\test_11_mqtt_extended.py tests\test_17_multisocket_extended.py --run-long
```

The script is named for MQTT, but accepts explicit paths to other test files.
The broker is needed whenever the selected tests include the mixed MQTT case.

## 6. Read the results

The final pytest summary reports `passed`, `failed`, `error`, `skipped`,
`xfailed` and `xpassed`. A skipped or XFAIL case is not a pass. Review the
reason next to each result and the local `pnet_run.log` for details. Some TLS
cases are skipped because they need a different broker configuration or
certificate verification in firmware. UART timeouts may need board recovery.

To clear the password when finished:

```powershell
Remove-Item Env:PNET_PSK
```
