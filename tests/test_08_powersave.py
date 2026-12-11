"""PS-001..035 power-save scenarios using the suite's TCP peers.

Command acceptance and driver traces do not prove physical sleep or NCP readback.
PS-014, PS-015 and PS-018 require equipment not supported by this suite.
PS-010 and PS-030 have long run times.

Run directly with ``python tests\\test_08_powersave.py`` after configuring
testbed.local.yaml. The board must already have the test firmware flashed.
"""
if __name__ == '__main__':
    import os
    import re
    import sys
    import time
    from pathlib import Path

    import yaml

    suite = Path(__file__).resolve().parent.parent
    testbed_file = suite / 'testbed.local.yaml'
    config = yaml.safe_load(testbed_file.read_text(encoding='utf-8'))
    hardware = config['hardware']
    zephyr = (suite / hardware['zephyr_base']).resolve()
    build = (suite / hardware['build_dir']).resolve()
    os.environ['ZEPHYR_BASE'] = str(zephyr)
    os.environ['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'
    sys.path[:0] = [
        str(suite),
        str(zephyr / 'scripts' / 'pylib' / 'pytest-twister-harness' / 'src'),
        str(zephyr / 'scripts' / 'pylib' / 'twister'),
    ]

    import pytest
    from twister_harness.device.hardware_adapter import HardwareAdapter
    from twister_harness.exceptions import TwisterHarnessTimeoutException
    from twister_harness.helpers.shell import Shell

    def use_loaded_firmware(self):
        print('Using loaded firmware; flashing disabled')

    def wait_for_prompt(self, timeout=None):
        deadline = time.monotonic() + (timeout or self.base_timeout)
        self._device.clear_buffer()
        while time.monotonic() < deadline:
            self._device.write(b'shell echo\n')
            try:
                lines = self._device.readlines_until(
                    regex=re.escape(self.prompt.rstrip()), timeout=0.5, print_output=False)
            except TwisterHarnessTimeoutException:
                continue
            if any(self.prompt in line for line in lines):
                return True
        return False

    HardwareAdapter._flash_and_run = use_loaded_firmware
    Shell.wait_for_prompt = wait_for_prompt
    args = [
        str(Path(__file__).resolve()),
        '-p', 'twister_harness.plugin',
        '--twister-harness',
        '--device-type=hardware',
        f'--device-serial={hardware["serial"]}',
        f'--device-serial-baud={hardware["baud"]}',
        f'--runner={hardware["runner"]}',
        f'--device-id={hardware["device_id"]}',
        f'--build-dir={build}',
        f'--testbed={testbed_file}',
        f'--known-issues={testbed_file}',
        '-v',
    ]
    raise SystemExit(pytest.main(args + sys.argv[1:]))

from contextlib import contextmanager
import re
import threading
import time

import pytest

from pnet_lib.client import Pnet, token

pytestmark = pytest.mark.power


@pytest.fixture(scope='module', autouse=True)
def reset_power_save_session(pnet: Pnet):
    """Start from known state even when running against already-loaded firmware."""
    pnet.reset()


def _connect(pnet: Pnet, testbed):
    return pnet.connect(testbed.wifi.ssid, testbed.wifi.psk,
                        timeout=testbed.wifi.connect_timeout_s,
                        post_connect_delay_s=testbed.wifi.post_connect_delay_s)


def _echo(pnet: Pnet, peer, tag: str):
    msg = token(tag)
    pnet.tcp_tx(msg)
    if peer is not None:
        assert peer.tcp[0].wait_received(msg.encode()), f'TCP peer missed {msg}'
    pnet.tcp_rx(msg)


def _fresh_init(pnet: Pnet, record_property):
    pnet.reset()  # wait_reboot already waits for boot and settles for three seconds
    pnet.init()
    record_property('versions', pnet.fw_version())


@contextmanager
def _variant(failures, label):
    """Keep testing independent variants after assertion failures, not transport errors."""
    try:
        yield
    except AssertionError as exc:
        failures.append(f'{label}: {exc}')


def _cleanup_variant(pnet: Pnet):
    errors = pnet.cleanup()
    assert not errors, '\n'.join(errors)


def _before_connect_li(pnet, testbed, peer, tcp_addr, interval, record_property, settle_s=0):
    _fresh_init(pnet, record_property)
    res = pnet.ps_li(interval)
    record_property('listen_interval_output', res.text)
    _connect(pnet, testbed)
    pnet.ps(1)
    if settle_s:
        time.sleep(settle_s)
    pnet.tcp_connect(*tcp_addr(0))
    _echo(pnet, peer, f'li{interval}')


def _after_connect_li(online, peer, tcp_addr, interval, record_property):
    res = online.run(f'pnet ps_li {interval}')
    record_property('listen_interval_output', res.text)
    assert res.has('WIFI_PS_PARAM_LISTEN_INTERVAL failed') and not res.has('Done'), res
    online.tcp_connect(*tcp_addr(0))
    _echo(online, peer, f'li{interval}reject')


def _receive_hex(pnet, expected):
    received = ''
    while len(received) < len(expected):
        result = pnet.tcp_rx(timeout=30)
        lines = result.lines
        starts = [i for i, line in enumerate(lines) if 'TCP recv: ' in line]
        assert len(starts) == 1, f'Expected one TCP receive line: {result}'
        start = starts[0]
        fragments = [lines[start].split('TCP recv: ', 1)[1], *lines[start + 1:]]
        chunks = []
        for index, fragment in enumerate(fragments):
            fragment = fragment.strip()
            match = re.fullmatch(r'([0-9A-F]+)(?:\[\d{2}:\d{2}:\d{2}[.,\d]+\].*)?', fragment)
            if match:
                chunks.append(match.group(1))
            else:
                assert index and (not fragment or fragment.startswith('uart:~$')
                                  or re.match(r'\[\d{2}:\d{2}:\d{2}[.,\d]+\]', fragment)), (
                    f'Unexpected TCP receive output: {result}')
        assert chunks, f'Invalid TCP receive data: {result}'
        received += ''.join(chunks)
        assert len(received) <= len(expected), 'Received more data than expected'
    assert received == expected, 'TCP data differed or was out of order'


@pytest.mark.scope_id('PS-001')
@pytest.mark.requires('tcp_peer')
def test_ps_enable_disable(online: Pnet, peer, tcp_addr):
    online.tcp_connect(*tcp_addr(0))
    for state in (1, 0):
        online.ps(state)
        _echo(online, peer, f'PS001{state}')


@pytest.mark.scope_id('PS-002')
@pytest.mark.requires('tcp_peer', 'wifi')
def test_psr_then_enable(pnet: Pnet, testbed, peer, tcp_addr, record_property):
    _fresh_init(pnet, record_property)
    res = pnet.psr()
    record_property('psr_output', res.text)
    _connect(pnet, testbed)
    pnet.ps(1)
    pnet.tcp_connect(*tcp_addr(0))
    _echo(pnet, peer, 'PS002')


@pytest.mark.scope_id('PS-003')
@pytest.mark.requires('tcp_peer', 'wifi')
def test_listen_interval_1_before_connect(pnet: Pnet, peer, tcp_addr, testbed, record_property):
    _before_connect_li(pnet, testbed, peer, tcp_addr, 1, record_property)


@pytest.mark.negative
@pytest.mark.scope_id('PS-004')
@pytest.mark.requires('tcp_peer')
def test_listen_interval_1_after_connect(online: Pnet, peer, tcp_addr, record_property):
    _after_connect_li(online, peer, tcp_addr, 1, record_property)


@pytest.mark.scope_id('PS-005')
@pytest.mark.requires('local_peer')
def test_disable_during_tcp_traffic(online: Pnet, peer, tcp_addr, record_property):
    peer.tcp[0].set_mode('silent')
    online.ps(1)
    online.tcp_connect(*tcp_addr(0))
    stop = threading.Event()
    started = threading.Event()
    sent = []
    errors = []

    def push_traffic():
        try:
            for i in range(500):
                if stop.is_set():
                    break
                data = f'A{i:07X}'
                peer.tcp[0].push(data.encode('ascii'))
                sent.append((time.monotonic(), data))
                started.set()
                if stop.wait(0.01):
                    break
        except (OSError, TimeoutError) as exc:
            errors.append(exc)
            started.set()

    worker = threading.Thread(target=push_traffic, daemon=True)
    worker.start()
    try:
        assert started.wait(10), 'Peer did not start traffic'
        assert not errors, f'Peer traffic failed: {errors}'
        start = time.monotonic()
        online.ps(0)
        end = time.monotonic()
        time.sleep(0.1)
    finally:
        stop.set()
        worker.join(timeout=10)
    assert not worker.is_alive(), 'Peer traffic did not stop'
    assert not errors, f'Peer traffic failed: {errors}'
    assert any(start <= timestamp <= end for timestamp, _ in sent), (
        'No peer traffic was observed during the PS disable command')
    record_property('peer_messages_during_disable',
                    sum(start <= timestamp <= end for timestamp, _ in sent))
    _receive_hex(online, ''.join(data for _, data in sent))


@pytest.mark.scope_id('PS-006')
@pytest.mark.requires('tcp_peer')
def test_disable_while_sleeping(online: Pnet, testbed, peer, tcp_addr):
    online.ps(1)
    time.sleep(testbed.ps.idle_before_wake_s)
    online.ps(0)
    online.tcp_connect(*tcp_addr(0))
    _echo(online, peer, 'PS006')


@pytest.mark.scope_id('PS-007')
@pytest.mark.requires('tcp_peer')
def test_host_tx_wakes_module(online: Pnet, peer, tcp_addr, testbed):
    online.ps(1)
    online.tcp_connect(*tcp_addr(0))
    time.sleep(testbed.ps.idle_before_wake_s)
    msg = token('wake')
    online.tcp_tx(msg)                     # must succeed first time
    if peer is not None:
        assert peer.tcp[0].wait_received(msg.encode())
    online.tcp_rx(msg)


@pytest.mark.scope_id('PS-008')
@pytest.mark.requires('local_peer')
def test_inbound_rx_wakes_module(online: Pnet, peer, tcp_addr, testbed):
    peer.tcp[0].set_mode('silent')
    online.ps(1)
    online.tcp_connect(*tcp_addr(0))
    time.sleep(testbed.ps.idle_before_wake_s)
    msg = token('inbound')
    peer.tcp[0].push(msg.encode())
    online.tcp_rx(msg)


@pytest.mark.stress
@pytest.mark.scope_id('PS-009')
@pytest.mark.requires('local_peer')
def test_server_push_delay_sweep(online: Pnet, peer, tcp_addr, record_property):
    peer.tcp[0].set_mode('silent')
    online.ps(1)
    online.tcp_connect(*tcp_addr(0))
    for delay_ms in range(0, 2001, 50):
        outbound = token(f'out{delay_ms}')
        online.tcp_tx(outbound)
        assert peer.tcp[0].wait_received(outbound.encode()), f'Peer missed {outbound}'
        start = time.monotonic()
        time.sleep(delay_ms / 1000)
        inbound = token(f'in{delay_ms}')
        peer.tcp[0].push(inbound.encode())
        record_property(f'push_delay_{delay_ms}_ms', round((time.monotonic() - start) * 1000, 1))
        online.tcp_rx(inbound)
    record_property('physical_sleep', 'unverified')


@pytest.mark.stress
@pytest.mark.scope_id('PS-010')
@pytest.mark.requires('local_peer')
def test_tcp_traffic_interval_sweep(online: Pnet, peer, tcp_addr, record_property):
    online.ps(1)
    peer.tcp[0].set_mode('silent')
    online.tcp_connect(*tcp_addr(0))
    for interval_ms in (100, 300, 500, 700, 1000, 2000):
        payload = token(f'interval{interval_ms}')
        count = (120000 + interval_ms - 1) // interval_ms + 1
        start = time.monotonic()
        result = online.test_tcp_loop(*tcp_addr(0), count, interval_ms, payload, timeout=600)
        record_property(f'interval_{interval_ms}_elapsed_s', round(time.monotonic() - start, 2))
        assert result.passed, result.result
        assert peer.tcp[0].wait_received((payload * count).encode(), timeout=20), (
            f'Peer did not receive all data for {interval_ms} ms')
    peer.tcp[0].set_mode('echo')
    _echo(online, peer, 'PS010')
    record_property('physical_sleep', 'unverified')


@pytest.mark.scope_id('PS-011')
@pytest.mark.requires('tcp_peer')
def test_ps_idempotency_and_order(online: Pnet, testbed, peer, tcp_addr, record_property):
    failures = []
    with _variant(failures, 'repeated PS requests'):
        try:
            for state in (1, 1, 0, 0):
                online.ps(state)
            online.tcp_connect(*tcp_addr(0))
            _echo(online, peer, 'PS011repeat')
        finally:
            _cleanup_variant(online)
    with _variant(failures, 'PS before Wi-Fi'):
        _fresh_init(online, record_property)
        try:
            online.ps(1)
            _connect(online, testbed)
            online.tcp_connect(*tcp_addr(0))
            _echo(online, peer, 'PS011before')
        finally:
            _cleanup_variant(online)
    for order in ('ps_first', 'tcp_first'):
        with _variant(failures, order):
            _fresh_init(online, record_property)
            _connect(online, testbed)
            try:
                if order == 'ps_first':
                    online.ps(1)
                    online.tcp_connect(*tcp_addr(0))
                else:
                    online.ps(0)
                    online.tcp_connect(*tcp_addr(0))
                    _echo(online, peer, 'pre')
                    online.ps(1)
                _echo(online, peer, 'post')
            finally:
                _cleanup_variant(online)
    assert not failures, '\n'.join(failures)


@pytest.mark.scope_id('PS-012')
@pytest.mark.requires('tcp_peer')
def test_ps_iface_cycle_traffic(online: Pnet, testbed, peer, tcp_addr, record_property):
    """Verify recovery traffic, recording rather than guessing retained PS state."""
    online.ps(1)
    mark = online.sh.mark()
    online.iface_down()
    online.iface_up()
    _connect(online, testbed)
    record_property('ps_cycle_trace', '\n'.join(
        line for line in online.sh.lines_since(mark)
        if 'wifi_erpc_wifi:' in line and ('PST ' in line or 'PS TRACE:' in line)))
    record_property('ps_retention', 'unverified: no independent PS state readback')
    online.tcp_connect(*tcp_addr(0))
    _echo(online, peer, 'PS012')
    online.ps(0)


@pytest.mark.scope_id('PS-013')
def test_builtin_ps_toggle(pnet: Pnet, record_property):
    _fresh_init(pnet, record_property)
    result = pnet.test_ps_toggle(3, 300, 300)
    pnet.ps(0)
    assert result.passed, result.result


@pytest.mark.skip(reason='Blocked: TX wake fault injection is not available')
@pytest.mark.scope_id('PS-014')
def test_tx_wake_timeout_fault_injection():
    pass


@pytest.mark.skip(reason='Blocked: RX slave-ready fault injection is not available')
@pytest.mark.scope_id('PS-015')
def test_rx_wake_timeout_fault_injection():
    pass


@pytest.mark.scope_id('PS-016')
@pytest.mark.requires('tcp_peer', 'wifi')
def test_listen_interval_5_before_connect(pnet: Pnet, testbed, peer, tcp_addr, record_property):
    _before_connect_li(pnet, testbed, peer, tcp_addr, 5, record_property)


@pytest.mark.scope_id('PS-017')
@pytest.mark.negative
@pytest.mark.requires('wifi', 'tcp_peer')
def test_invalid_ps_arguments(pnet: Pnet, testbed, peer, tcp_addr, record_property):
    _fresh_init(pnet, record_property)
    failures = []
    with _variant(failures, 'pnet ps_li abc'):
        res = pnet.run('pnet ps_li abc')
        record_property('invalid_li_output', res.text)
        assert res.has('Invalid listen interval value') and not res.has('Done'), res
    record_property('li_numeric_range', 'unverified: allowed range not specified')
    pnet.ps_li(3)
    _connect(pnet, testbed)
    for command in ('pnet ps abc', 'pnet ps -1', 'pnet ps 2'):
        with _variant(failures, command):
            res = pnet.run(command)
            record_property(command, res.text)
            try:
                assert not res.has('Done') and res.search(r'(?i)\binvalid\b'), res
            finally:
                # Raw invalid input may enable PS without updating the client's tracked state.
                pnet.ps(0)
    pnet.ps(1)
    pnet.ps(0)
    pnet.tcp_connect(*tcp_addr(0))
    _echo(pnet, peer, 'PS017')
    assert not failures, '\n'.join(failures)


@pytest.mark.skip(reason='Blocked: calibrated power measurement is not available')
@pytest.mark.scope_id('PS-018')
def test_physical_sleep_measurement():
    pass


@pytest.mark.scope_id('PS-019')
@pytest.mark.requires('wifi', 'tcp_peer')
def test_psr_listen_interval_order(pnet: Pnet, testbed, peer, tcp_addr, record_property):
    failures = []
    for order, expected_li in (('li_then_psr', 10), ('psr_then_li', 5)):
        with _variant(failures, order):
            _fresh_init(pnet, record_property)
            try:
                if order == 'li_then_psr':
                    pnet.ps_li(5)
                    pnet.psr()
                else:
                    pnet.psr()
                    pnet.ps_li(5)
                mark = pnet.sh.mark()
                _connect(pnet, testbed)
                trace = '\n'.join(pnet.sh.lines_since(mark))
                intervals = re.findall(r'PS: pushing LISTEN_INTERVAL=(\d+) before connect', trace)
                record_property(f'{order}_requested_intervals', intervals)
                record_property('ncp_readback', 'unverified: driver request trace only')
                assert intervals, 'No driver listen-interval request trace captured'
                assert all(int(li) == expected_li for li in intervals), intervals
                pnet.tcp_connect(*tcp_addr(0))
                _echo(pnet, peer, f'PS019{order}')
            finally:
                _cleanup_variant(pnet)
    assert not failures, '\n'.join(failures)


@pytest.mark.negative
@pytest.mark.scope_id('PS-020')
@pytest.mark.requires('tcp_peer')
def test_psr_after_connect(online: Pnet, peer, tcp_addr, record_property):
    res = online.run('pnet psr')
    record_property('psr_output', res.text)
    assert res.has('Wifi power save configs setup failed') and not res.has(
        'Wifi power save configs setup done'), res
    online.tcp_connect(*tcp_addr(0))
    _echo(online, peer, 'PS020')


@pytest.mark.scope_id('PS-021')
@pytest.mark.requires('local_peer')
def test_large_inbound_tcp_with_ps(online: Pnet, peer, tcp_addr, record_property):
    peer.tcp[0].set_mode('silent')
    online.ps(1)
    online.tcp_connect(*tcp_addr(0))
    for size in (4096, 16384, 65536):
        expected = ''.join(f'{i:08X}' for i in range(size // 8))
        peer.tcp[0].push(expected.encode('ascii'))
        _receive_hex(online, expected)
        record_property(f'received_bytes_{size}', size)


@pytest.mark.scope_id('PS-022')
@pytest.mark.requires('tcp_peer', 'wifi')
def test_listen_interval_3_before_connect(pnet: Pnet, peer, tcp_addr, testbed, record_property):
    _before_connect_li(pnet, testbed, peer, tcp_addr, 3, record_property, settle_s=1)


@pytest.mark.scope_id('PS-023')
@pytest.mark.requires('tcp_peer', 'wifi')
def test_listen_interval_10_before_connect(pnet: Pnet, peer, tcp_addr, testbed, record_property):
    _before_connect_li(pnet, testbed, peer, tcp_addr, 10, record_property)


@pytest.mark.negative
@pytest.mark.scope_id('PS-024')
@pytest.mark.requires('tcp_peer')
def test_listen_interval_3_after_connect(online: Pnet, peer, tcp_addr, record_property):
    _after_connect_li(online, peer, tcp_addr, 3, record_property)


@pytest.mark.negative
@pytest.mark.scope_id('PS-025')
@pytest.mark.requires('tcp_peer')
def test_listen_interval_5_after_connect(online: Pnet, peer, tcp_addr, record_property):
    _after_connect_li(online, peer, tcp_addr, 5, record_property)
