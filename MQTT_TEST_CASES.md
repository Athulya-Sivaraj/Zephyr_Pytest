# pnet MQTT Test Cases

Automated MQTT tests for the `pnet` shell firmware (nRF54LM20 host, RA6W2 Wi-Fi NCP over eRPC).
Tests live in `tests/test_07_mqtt.py` (basic) and `tests/test_11_mqtt_extended.py` (extended), plus one
mixed-socket case in `tests/test_17_multisocket_extended.py`. 125 cases are collected from the two MQTT files.

## 1. Test setup

| Item | Value |
|---|---|
| Board | nRF54LM20 DK, serial `COM25`, J-Link `1051899880` |
| Wi-Fi AP | `MERCUSYS_9CA5_5G` (WPA2) |
| Broker | Mosquitto on the test PC, plain `1883`, TLS `8883` (started and stopped by the suite) |
| Config | `testbed.local.yaml` (`wifi.*`, `mqtt.*`) |
| Run script | `run_mqtt_tests.ps1` |

## 2. How a test runs

```
pytest (PC) --UART--> board (pnet shell) --Wi-Fi--> Mosquitto --LAN--> pytest's paho client (PC)
```

1. **Board bring-up (fixtures):** `pnet init`, `pnet fw_version`, `pnet connect "<ssid>" "<psk>"`, wait for `IP configuration applied`.
2. **Broker connect:** `pnet mqtt_connect "<broker>" <port> <client_id>`, expecting `MQTT connect successful`.
3. **Test steps:** `pnet mqtt_publish`, `pnet mqtt_subscribe`, and so on. After every command the harness sends `shell echo <marker>` so it knows the command has finished.
4. **After the test (`board_guard`):** scan the UART for crashes (`ASSERTION FAIL`, HardFault, stack overflow, unexpected reboot), clean up, and reboot the board if a command stalled.

## 3. How results are verified

Two independent checks, so a test cannot pass only because the board printed "success":

| Check | What is compared |
|---|---|
| Board side | The reply text of each shell command: `MQTT connect successful`, `MQTT publish successful ... qos=N`, `MQTT subscribe successful`, `MQTT disconnect successful`, `Invalid port`, `Invalid qos, use 0 or 1`, `MQTT connect failed`. |
| Broker side | A separate paho client on the PC. For board-to-PC tests it must receive the exact payload (and QoS). For PC-to-board tests the board's UART must show `MQTT PUBLISH received on topic '<topic>' (len=N, QoS=N)` and the payload. |

Each test uses a random topic (`pnet/pytest/<name>/<8 hex>`) and payload, so earlier messages cannot cause a false pass.

## 4. Test cases: `test_07_mqtt.py`

| Test | Scope ID | Cases | What it verifies |
|---|---|---|---|
| `test_connect_disconnect_plain` | MQTT-001 | 1 | Connects to the broker on 1883 and disconnects. |
| `test_connect_tls` | MQTT-002 | 1 | Connects to 8883 (the firmware selects TLS on this port) and disconnects. |
| `test_connect_invalid_broker` | MQTT-005 | 2 | An unknown host or a closed port never prints `MQTT connect successful`; the shell stays responsive. |
| `test_qos_matrix_dut_publishes` | MQTT-007 | 4 | Board publishes at QoS 0/1; the PC subscriber (QoS 0/1) receives the exact payload. |
| `test_plain_publish_subscribe_round_trip` | MQTT-006 | 1 | In one session, a board publish reaches the PC and a PC publish reaches the board. |
| `test_inbound_message` | MQTT-009 | 2 | Board subscribes (QoS 0/1); its UART shows the payload the PC published. |
| `test_multiple_topics` | MQTT-010 | 2 | 2 or 4 board subscriptions each receive their own message. |
| `test_publish_interval` | MQTT-013 | 8 | 10 publishes at 0.1 / 0.5 / 1 / 5 s gaps. QoS 1 delivers all 10; QoS 0 at least 9. (5 s: long-running.) |
| `test_connect_disconnect_cycles` | MQTT-014 | 1 | 10 connect and disconnect cycles succeed. |
| `test_iface_down_then_mqtt_reconnect` | MQTT-015 | 1 | After interface down/up and Wi-Fi reconnect, MQTT reconnects and receives a message. (long-running) |
| `test_keepalive_idle` | MQTT-017 | 2 | After 150 s idle with power save off/on, a publish still works. (long-running) |
| `test_pubsub_with_power_save` | MQTT-018 | 1 | Publish and receive work with power save on after idle gaps. (long-running) |

## 5. Test cases: `test_11_mqtt_extended.py`

| Test | Scope ID | Cases | What it verifies |
|---|---|---|---|
| `test_plain_connect_disconnect` | MQTT-001 | 2 | Connect with an explicit and with the default client ID; reply shows `host:port`; a second disconnect is harmless. |
| `test_tls_publish_reaches_plain_subscriber` | MQTT-002 | 1 | A publish made over TLS (8883) reaches a plain PC subscriber. |
| `test_tls_untrusted_broker_rejected` | - | 1 | Skipped: the firmware does not verify the broker certificate (`TLS_PEER_VERIFY_NONE`). |
| `test_port_8883_without_tls_listener_rejected` | - | 1 | Skipped when the broker has a TLS listener on 8883 (needs a plain-only broker). |
| `test_tls_listener_on_other_port_uses_plain_transport` | - | 1 | Skipped when `tls_port` is 8883. |
| `test_invalid_port_value` | MQTT-005 | 7 | Ports `0`, `65536`, `70000`, `-1`, `abc`, `12x`, `4294967296` print `Invalid port`. |
| `test_connect_too_many_arguments` | MQTT-005 | 1 | A fifth argument is rejected (`wrong parameter count`); the shell stays alive. |
| `test_connect_refused_or_unreachable` | MQTT-005 | 2 | A closed port, or an unused address on the subnet, gives `MQTT connect failed`; a normal connect works afterwards. |
| `test_hostname_rejected` | - | 9 | Bad names (empty label, label over 63 characters, leading/trailing hyphens, spaces, symbols, `999.999.999.999`, `300.1.1.1`, empty, unresolvable) are rejected; a normal connect works afterwards. |
| `test_qos_matrix_outbound` | MQTT-007 | 4 | Board publishes; the PC receives it at the lower of the publish and subscribe QoS. |
| `test_qos_matrix_inbound` | MQTT-007 | 4 | PC publishes; the board reports the delivered QoS (`QoS=N`) as the lower of the two. |
| `test_inbound_message` | MQTT-009 | 2 | Board output shows the right topic and `len=N`. |
| `test_inbound_long_payload` | MQTT-035 | 4 | Inbound payloads of 63, 64, 150, 500 bytes: reported length is right and the first chunk prints intact. |
| `test_multiple_subscriptions` | MQTT-010 | 3 | 2, 4, 8 subscriptions each receive messages, twice over, so earlier ones survive later ones. |
| `test_publish_interval_matrix` | MQTT-013 | 8 | 8 publishes at 0 / 0.25 / 1 / 3 s gaps. QoS 1 complete and in order; QoS 0 at least 90% and in order. (3 s: long-running.) |
| `test_connect_disconnect_cycles` | MQTT-014 | 2 | 10 cycles with unique and with the same client ID, then a publish still reaches the PC. |
| `test_recovery_iface_cycle` | MQTT-015 | 1 | After interface down/up and reconnect, publish and receive both work. (long-running) |
| `test_recovery_publish_after_disconnect` | MQTT-015 | 1 | Publish after `mqtt_disconnect` either reconnects or says `MQTT not connected`; a new connect works. |
| `test_payload_with_spaces` | MQTT-020 | 6 | Payloads with spaces arrive byte for byte at QoS 0 and 1. |
| `test_payload_whitespace_preserved` | MQTT-021 | 5 | Leading, trailing, repeated, and all-space payloads arrive unchanged. |
| `test_payload_symbols` | MQTT-022 | 11 | Payloads such as `$HOME`, `$(date)`, `a;b|c`, redirects, `%s`, quotes, backticks, `#`, wildcards arrive exactly as sent. |
| `test_payload_sizes` | - | 6 | Payloads of 1, 2, 63, 64, 100, 150 bytes arrive complete. |
| `test_payload_limit_never_truncated` | - | 9 | Around the 255-character shell line limit, a publish is either delivered exactly or rejected, never cut short. |
| `test_qos1_success_means_acked_and_delivered` | MQTT-029 | 1 | Five QoS 1 publishes each print success with no `PUBACK failed` and reach the PC; ack latency is recorded. |
| `test_invalid_qos_then_recover` | MQTT-030, MQTT-008 | 6 | QoS `2`, `-1`, `abc`, `1.5`, `99`, `1x` print `Invalid qos, use 0 or 1` for publish and subscribe; nothing reaches the broker; a normal publish still works. |
| `test_keepalive_120s_session_survives` | MQTT-017 | 1 | Session stays up for 120 s idle, then a publish arrives, with no silent reconnect. (long-running) |

## 6. Related MQTT case in another file

| Test | File | What it verifies |
|---|---|---|
| `test_mixed_tcp_udp_and_mqtt` | `test_17_multisocket_extended.py` | An MQTT publish still reaches the PC while 1 TCP socket and a UDP socket are open (together with MQTT these fill the 3 usable socket slots). |

## 7. Running

```powershell
Set-Location '<repo>\zephyr_wifi_examples\pnet_shell\pnet_pytest'
powershell -ExecutionPolicy Bypass -File .\run_mqtt_tests.ps1                       # both MQTT files
powershell -ExecutionPolicy Bypass -File .\run_mqtt_tests.ps1 tests\test_07_mqtt.py # one file
powershell -ExecutionPolicy Bypass -File .\run_mqtt_tests.ps1 --run-long            # include long-running tests
```

Requirements: PC on the same Wi-Fi as the board and kept awake, board connected by USB, `west` and `nrfutil` available
(the script adds them to `PATH`), and no stale `PNET_*` environment variables (the script clears them).

## 8. Results and known limitations

| Item | Status |
|---|---|
| Last reported full run, before removing the three XFAIL entries | 119 passed, 3 skipped, 3 XFAIL. |
| Skipped (3) | Three TLS cases require different broker or firmware configurations. Long-running cases require `--run-long`. |
| TLS | The firmware does not verify the broker certificate, so TLS tests prove connection and delivery on 8883, not certificate trust. |
| Previously blocked MQTT cases | `MQTT-013[0-5]`, `MQTT-013[1-5]`, and `MQTT-017[1]` passed two targeted runs and are no longer marked XFAIL. They require `--run-long`; monitor for recurrence of the earlier hangs. |
