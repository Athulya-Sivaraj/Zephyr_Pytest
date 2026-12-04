"""MQTT (extended) - TLS/port selection, invalid broker input, payload handling, QoS and keepalive.

Companion to test_07_mqtt.py: same broker (testbed.mqtt) and the same host-side paho client acting
as an independent observer. Payloads are sent quoted so they may hold spaces and symbols; the host
must receive them byte for byte.
"""
import re
import time

import pytest

from pnet_lib.client import Pnet, shell_argument, token

pytestmark = [pytest.mark.functional, pytest.mark.requires('mqtt')]
host_mqtt = pytest.mark.requires('host_mqtt')

SHELL_CMD_BUFF = 256         # CONFIG_SHELL_CMD_BUFF_SIZE of the firmware build; a line holds 255 chars
TLS_PORT = 8883              # src/pnet.c enables TLS only for this broker port
KEEPALIVE_IDLE_S = 120       # firmware keepalive is 45 s; 120 s covers more than two periods

CONNECT_OK = 'MQTT connect successful'
PUBLISH_OK = 'MQTT publish successful'
INBOUND = re.compile(r"MQTT PUBLISH received on topic '(?P<topic>[^']*)' \(len=(?P<len>\d+), QoS=(?P<qos>\d)\)")
SHELL_PROMPT = 'uart:~$ '
LOG_LINE = re.compile(r'\[\d{2}:\d{2}:\d{2}\.\d{3},\d{3}\] <\w+> [^\n]*')
PRINT_CHUNK = 63             # the firmware prints inbound payloads in chunks of this many bytes


@pytest.fixture
def mqtt(online: Pnet, testbed):
    online.mqtt_connect(testbed.mqtt.host, testbed.mqtt.port, f'{testbed.mqtt.client_id}-{token("c")[-8:]}')
    return online


@pytest.fixture
def observed(mqtt: Pnet, mqtt_host_client, testbed):
    """Connected DUT, host client already subscribed to a fresh topic."""
    t = topic(testbed, 'payload')
    mqtt_host_client.subscribe(t, 1)
    return mqtt, mqtt_host_client, t


@pytest.fixture
def tls_broker(testbed):
    if testbed.mqtt.tls_port != TLS_PORT:
        pytest.skip(f'firmware selects TLS only for port {TLS_PORT}; set mqtt.tls_port: {TLS_PORT}')
    return testbed.mqtt.host, testbed.mqtt.tls_port


def topic(testbed, name: str) -> str:
    return f'{testbed.mqtt.topic_prefix}/{name}/{token("t")[-8:]}'


def publish(pnet: Pnet, t: str, payload: str, qos: int = 1, timeout: float = 90):
    """Publish with quoting, unlike Pnet.mqtt_publish which only takes one bare token."""
    return pnet.run(f'pnet mqtt_publish {shell_argument(t)} {shell_argument(payload)} {qos}', timeout)


def host_payloads(client, t: str) -> list[bytes]:
    return [payload for payload, _ in client.messages_for_topic(t)]


def host_qos(client, t: str, payload: str) -> list[int]:
    return [qos for received, qos in client.messages_for_topic(t) if received == payload.encode()]


def inbound_header(lines: list[str], t: str):
    text = '\n'.join(lines)
    found = [m for m in INBOUND.finditer(text) if m.group('topic') == t]
    assert found, f'No MQTT PUBLISH header for {t}\n{text}'
    return found[-1]


def connect_attempt(pnet: Pnet, host_arg: str, port, client_id: str = 'pnet-ext', timeout: float = 150):
    """Raw connect that may fail. host_arg is already quoted."""
    res = pnet.run(f'pnet mqtt_connect {host_arg} {port} {client_id}', timeout)
    if CONNECT_OK in res.text:
        pnet.state.mqtt_connected = True        # so the cleanup closes it
    return res


def assert_rejected(pnet: Pnet, res, expected: str) -> None:
    assert CONNECT_OK not in res.text, res
    assert expected in res.text, res
    assert pnet.responsive()
    pnet.sh.check_fatal()


def assert_plain_connect_works(pnet: Pnet, testbed) -> None:
    pnet.mqtt_connect(testbed.mqtt.host, testbed.mqtt.port, f'{testbed.mqtt.client_id}-rec')


def max_payload(t: str) -> int:
    """Largest payload whose full publish command still fits the shell line buffer."""
    size = 0
    while len(f'pnet mqtt_publish {shell_argument(t)} {shell_argument("x" * (size + 1))} 1') < SHELL_CMD_BUFF:
        size += 1
    return size


# ---------------------------------------------------------------------- connect / disconnect
@pytest.mark.scope_id('MQTT-001')
@pytest.mark.parametrize('client_id', ['explicit', 'default'])
def test_plain_connect_disconnect(online: Pnet, testbed, client_id):
    host, port = testbed.mqtt.host, testbed.mqtt.port
    if client_id == 'explicit':
        res = online.mqtt_connect(host, port, f'{testbed.mqtt.client_id}-ext')
    else:                                       # firmware falls back to its built-in client id
        res = online.run(f'pnet mqtt_connect {shell_argument(host)} {port}', 120)
        assert CONNECT_OK in res.text, res
        online.state.mqtt_connected = True
    assert f'{host}:{port}' in res.text, res
    online.mqtt_disconnect()
    online.mqtt_disconnect()                    # a second disconnect must be harmless


# ---------------------------------------------------------------------- TLS and port selection
@pytest.mark.scope_id('MQTT-002')
@pytest.mark.requires('mqtt_tls')
@host_mqtt
def test_tls_publish_reaches_plain_subscriber(online: Pnet, tls_broker, mqtt_host_client, testbed):
    host, port = tls_broker
    t = topic(testbed, 'tls')
    mqtt_host_client.subscribe(t, 1)
    online.mqtt_connect(host, port, f'pnet-tls-{token("c")[-6:]}')
    msg = token('tls')
    online.mqtt_publish(t, msg, 1)
    assert mqtt_host_client.wait_message(t, msg), f'host never received {msg} published over TLS'


@pytest.mark.requires('mqtt_tls')
def test_tls_untrusted_broker_rejected():
    pytest.skip('FW-dep: PNET_MQTT_TLS_PEER_VERIFY is TLS_PEER_VERIFY_NONE in src/pnet.c, '
                'so the broker certificate is not validated against the CA yet')


def test_port_8883_without_tls_listener_rejected(online: Pnet, testbed):
    if testbed.mqtt.tls_port == TLS_PORT:
        pytest.skip('the broker has a TLS listener on 8883; this case needs a plain-only broker')
    res = connect_attempt(online, shell_argument(testbed.mqtt.host), TLS_PORT)
    assert_rejected(online, res, 'MQTT connect failed')
    assert_plain_connect_works(online, testbed)


@pytest.mark.requires('mqtt_tls')
def test_tls_listener_on_other_port_uses_plain_transport(online: Pnet, testbed):
    if testbed.mqtt.tls_port == TLS_PORT:
        pytest.skip('tls_port is 8883; covered by test_07_mqtt::test_connect_tls')
    res = connect_attempt(online, shell_argument(testbed.mqtt.host), testbed.mqtt.tls_port)
    assert_rejected(online, res, 'MQTT connect failed')
    assert_plain_connect_works(online, testbed)


# ---------------------------------------------------------------------- invalid broker host / port
@pytest.mark.negative
@pytest.mark.scope_id('MQTT-005')
@pytest.mark.parametrize('port', ['0', '65536', '70000', '-1', 'abc', '12x', '4294967296'],
                         ids=['zero', 'gt_65535', 'much_gt_65535', 'negative', 'text', 'trailing_text', 'overflow32'])
def test_invalid_port_value(online: Pnet, testbed, port):
    res = online.run(f'pnet mqtt_connect {shell_argument(testbed.mqtt.host)} {port} pnet-bad', 30)
    assert_rejected(online, res, 'Invalid port')


@pytest.mark.negative
@pytest.mark.scope_id('MQTT-005')
def test_connect_too_many_arguments(online: Pnet, testbed):
    # The Zephyr shell enforces the argument count before the firmware's own usage text can run.
    res = online.run(f'pnet mqtt_connect {shell_argument(testbed.mqtt.host)} {testbed.mqtt.port} pnet-bad extra', 30)
    assert CONNECT_OK not in res.text, res
    assert 'wrong parameter count' in res.text or 'Usage: pnet mqtt_connect' in res.text, res
    assert online.responsive()
    online.sh.check_fatal()


@pytest.mark.negative
@pytest.mark.scope_id('MQTT-005')
@pytest.mark.parametrize('target', ['refused', 'unreachable'])
def test_connect_refused_or_unreachable(online: Pnet, testbed, target):
    if target == 'refused':
        host, port = testbed.mqtt.host, 1
    else:
        if not testbed.peer.ip:
            pytest.skip('needs peer.ip to pick an unused address on the same subnet')
        host, port = testbed.peer.ip.rsplit('.', 1)[0] + '.254', testbed.mqtt.port
        if host == testbed.mqtt.host:
            pytest.skip('.254 is the broker itself')
    res = connect_attempt(online, shell_argument(host), port)
    assert_rejected(online, res, 'MQTT connect failed')
    assert_plain_connect_works(online, testbed)


@pytest.mark.negative
@pytest.mark.parametrize('host', ['no-such-broker.invalid', 'a..b', 'x' * 64 + '.invalid', '-bad-.invalid',
                                  'bad host name', 'bad_host!.invalid', '999.999.999.999', '300.1.1.1', ''],
                         ids=['nxdomain', 'empty_label', 'label_gt63', 'hyphens', 'space', 'symbols',
                              'octets_999', 'octet_300', 'empty'])
def test_hostname_rejected(online: Pnet, testbed, host):
    res = connect_attempt(online, shell_argument(host), testbed.mqtt.port, timeout=120)
    assert_rejected(online, res, 'MQTT connect failed')
    assert_plain_connect_works(online, testbed)


# ---------------------------------------------------------------------- QoS matrix
@pytest.mark.scope_id('MQTT-007')
@host_mqtt
@pytest.mark.parametrize('pub_qos', [0, 1])
@pytest.mark.parametrize('sub_qos', [0, 1])
def test_qos_matrix_outbound(mqtt: Pnet, mqtt_host_client, testbed, pub_qos, sub_qos):
    """DUT publishes; the broker delivers at min(publish QoS, subscription QoS)."""
    t = topic(testbed, 'qos-out')
    mqtt_host_client.subscribe(t, sub_qos)
    msg = token('qo')
    res = mqtt.mqtt_publish(t, msg, pub_qos)
    assert f'qos={pub_qos}' in res.text, res
    assert mqtt_host_client.wait_message(t, msg), f'host never received {msg}'
    assert host_qos(mqtt_host_client, t, msg) == [min(pub_qos, sub_qos)]


@pytest.mark.scope_id('MQTT-007')
@host_mqtt
@pytest.mark.parametrize('pub_qos', [0, 1])
@pytest.mark.parametrize('sub_qos', [0, 1])
def test_qos_matrix_inbound(mqtt: Pnet, mqtt_host_client, testbed, pub_qos, sub_qos):
    """Host publishes; the DUT reports the QoS it was delivered at."""
    t = topic(testbed, 'qos-in')
    mqtt.mqtt_subscribe(t, sub_qos)
    msg = token('qi')
    mqtt_host_client.publish(t, msg, pub_qos)
    header = inbound_header(mqtt.sh.wait_for(re.escape(msg), timeout=20), t)
    assert int(header.group('qos')) == min(pub_qos, sub_qos), header.group(0)


# ---------------------------------------------------------------------- inbound messages
@pytest.mark.scope_id('MQTT-009')
@host_mqtt
@pytest.mark.parametrize('qos', [0, 1])
def test_inbound_message(mqtt: Pnet, mqtt_host_client, testbed, qos):
    t = topic(testbed, 'in')
    mqtt.mqtt_subscribe(t, qos)
    msg = token('in')
    mqtt_host_client.publish(t, msg, qos)
    header = inbound_header(mqtt.sh.wait_for(re.escape(msg), timeout=20), t)
    assert int(header.group('len')) == len(msg)


@pytest.mark.scope_id('MQTT-035')
@host_mqtt
@pytest.mark.parametrize('size', [63, 64, 150, 500])      # firmware prints inbound payloads in 63-byte chunks
def test_inbound_long_payload(mqtt: Pnet, mqtt_host_client, testbed, size):
    """Chunked printk output gets the shell prompt injected between chunks, so check the
    reported length plus the first (unique) chunk instead of one contiguous line."""
    t = topic(testbed, 'long')
    mqtt.mqtt_subscribe(t, 1)
    msg = token('lp', size)
    mark = mqtt.sh.mark()
    mqtt_host_client.publish(t, msg, 1)
    mqtt.sh.wait_for(rf"MQTT PUBLISH received on topic '{re.escape(t)}' \(len={size},", timeout=30)
    time.sleep(3)                               # the payload chunks follow the header line
    text = '\n'.join(mqtt.sh.lines_since(mark))
    assert int(inbound_header(text.splitlines(), t).group('len')) == size
    printed = ''.join(LOG_LINE.sub('', text).replace(SHELL_PROMPT, '').split())
    assert msg[:PRINT_CHUNK] in printed, f'first payload chunk not printed intact\n{text[-1500:]}'


@pytest.mark.scope_id('MQTT-010')
@host_mqtt
@pytest.mark.parametrize('n_topics', [2, 4, 8])
def test_multiple_subscriptions(mqtt: Pnet, mqtt_host_client, testbed, n_topics):
    topics = [topic(testbed, f'multi{i}') for i in range(n_topics)]
    for t in topics:
        mqtt.mqtt_subscribe(t, 1)
    for _ in range(2):                          # earlier subscriptions must survive later ones
        for t in topics:
            msg = token('m')
            mqtt_host_client.publish(t, msg, 1)
            inbound_header(mqtt.sh.wait_for(re.escape(msg), timeout=20), t)


# ---------------------------------------------------------------------- publish interval matrix
@pytest.mark.scope_id('MQTT-013')
@host_mqtt
@pytest.mark.parametrize('interval_s', [0, 0.25, 1, pytest.param(3, marks=pytest.mark.long_running)])
@pytest.mark.parametrize('qos', [0, 1])
def test_publish_interval_matrix(mqtt: Pnet, mqtt_host_client, testbed, interval_s, qos, record_property):
    t = topic(testbed, 'rate')
    mqtt_host_client.subscribe(t, 1)
    n = 8
    prefix = token('n')
    sent = [f'{prefix}-{i}' for i in range(n)]
    for msg in sent:
        mqtt.mqtt_publish(t, msg, qos)
        time.sleep(interval_s)
    expected = n if qos == 1 else (9 * n + 9) // 10
    mqtt_host_client.wait_for_count(t, expected, timeout=15)
    got = [p.decode() for p in host_payloads(mqtt_host_client, t)]
    record_property('mqtt_received', f'{len(got)}/{n}')
    if qos == 1:
        assert got == sent, f'QoS1 delivery not complete and in order: {got}'
    else:
        assert len(got) >= n * 0.9, f'QoS0: host received only {len(got)}/{n}'
        assert got == [m for m in sent if m in got], f'QoS0 messages out of order: {got}'


# ---------------------------------------------------------------------- connect / disconnect cycles
@pytest.mark.scope_id('MQTT-014')
@host_mqtt
@pytest.mark.parametrize('client_ids', ['unique', 'same'])
def test_connect_disconnect_cycles(online: Pnet, mqtt_host_client, testbed, client_ids):
    base = f'{testbed.mqtt.client_id}-cyc'
    for i in range(10):
        cid = f'{base}-{i}' if client_ids == 'unique' else base
        online.mqtt_connect(testbed.mqtt.host, testbed.mqtt.port, cid)
        online.mqtt_disconnect()
    t = topic(testbed, 'cycles')
    mqtt_host_client.subscribe(t, 1)
    online.mqtt_connect(testbed.mqtt.host, testbed.mqtt.port, f'{base}-final')
    msg = token('cyc')
    online.mqtt_publish(t, msg, 1)
    assert mqtt_host_client.wait_message(t, msg), 'session unusable after connect/disconnect cycles'


# ---------------------------------------------------------------------- recovery
@pytest.mark.recovery
@pytest.mark.long_running
@pytest.mark.scope_id('MQTT-015')
@host_mqtt
def test_recovery_iface_cycle(mqtt: Pnet, mqtt_host_client, testbed):
    t = topic(testbed, 'recover')
    mqtt_host_client.subscribe(t, 1)
    mqtt.iface_down()
    mqtt.iface_up()
    mqtt.connect(testbed.wifi.ssid, testbed.wifi.psk, timeout=testbed.wifi.connect_timeout_s,
                 post_connect_delay_s=testbed.wifi.post_connect_delay_s)
    mqtt.run('pnet mqtt_disconnect', timeout=60)        # release the stale client if FW kept it
    mqtt.mqtt_connect(testbed.mqtt.host, testbed.mqtt.port, f'{testbed.mqtt.client_id}-rec')
    mqtt.mqtt_subscribe(t, 1)
    out_msg = token('out')
    mqtt.mqtt_publish(t, out_msg, 1)
    assert mqtt_host_client.wait_message(t, out_msg), 'DUT publish lost after recovery'
    in_msg = token('in')
    mqtt_host_client.publish(t, in_msg, 1)
    inbound_header(mqtt.sh.wait_for(re.escape(in_msg), timeout=20), t)


@pytest.mark.recovery
@pytest.mark.scope_id('MQTT-015')
@host_mqtt
def test_recovery_publish_after_disconnect(mqtt: Pnet, mqtt_host_client, testbed):
    t = topic(testbed, 'redo')
    mqtt_host_client.subscribe(t, 1)
    mqtt.mqtt_disconnect()
    msg = token('re')
    res = mqtt.run(f'pnet mqtt_publish {shell_argument(t)} {msg} 1', 90)
    if PUBLISH_OK in res.text:                  # firmware reconnected with its saved settings
        mqtt.state.mqtt_connected = True
        assert mqtt_host_client.wait_message(t, msg)
    else:
        assert 'MQTT not connected' in res.text, res
        assert mqtt.responsive()
    mqtt.mqtt_connect(testbed.mqtt.host, testbed.mqtt.port, f'{testbed.mqtt.client_id}-rec')
    again = token('again')
    mqtt.mqtt_publish(t, again, 1)
    assert mqtt_host_client.wait_message(t, again)


# ---------------------------------------------------------------------- outbound payload content
@pytest.mark.scope_id('MQTT-020')
@host_mqtt
@pytest.mark.parametrize('qos', [0, 1])
@pytest.mark.parametrize('payload', ['hello world', 'a b c d e', 'one two three four'],
                         ids=['single_space', 'many_words', 'long_phrase'])
def test_payload_with_spaces(observed, payload, qos):
    pnet, host, t = observed
    res = publish(pnet, t, payload, qos)
    assert PUBLISH_OK in res.text, res
    assert host.wait_message(t, payload), f'host never received {payload!r}'
    assert host_payloads(host, t) == [payload.encode()]


@pytest.mark.scope_id('MQTT-021')
@host_mqtt
@pytest.mark.parametrize('payload', ['  lead', 'trail  ', '  a  b  ', 'x     y', ' ' * 10],
                         ids=['leading', 'trailing', 'lead_trail_inner', 'repeated_inner', 'only_spaces'])
def test_payload_whitespace_preserved(observed, payload):
    pnet, host, t = observed
    res = publish(pnet, t, payload, 1)
    assert PUBLISH_OK in res.text, res
    assert host.wait_message(t, payload), f'host never received {payload!r} (spaces trimmed or collapsed?)'
    assert host_payloads(host, t) == [payload.encode()]


SYMBOLS = [
    pytest.param('! @ # $ % & * ( ) [ ] { } : ; , . / ? - _ + =', id='punctuation_spaced'),
    pytest.param('!@#$%^&*()-_=+[]{}:;,./?<>|~', id='punctuation_compact'),
    pytest.param('$HOME ${PATH} $1 $$', id='dollar_vars'),
    pytest.param('$(date) a;b', id='command_substitution'),
    pytest.param('a;b|c&d&&e||f', id='separators'),
    pytest.param('x>y<z>>w 2>&1', id='redirects'),
    pytest.param('100% %s %d %n', id='percent'),
    pytest.param("it's a 'quoted' word", id='single_quotes'),
    pytest.param('`ls` `date`', id='backticks'),
    pytest.param('#not_a_comment # still_not', id='hash'),
    pytest.param('a*b?c[d]e', id='wildcards'),
]


@pytest.mark.scope_id('MQTT-022')
@host_mqtt
@pytest.mark.parametrize('payload', SYMBOLS)
def test_payload_symbols(observed, payload):
    pnet, host, t = observed
    res = publish(pnet, t, payload, 1)
    assert PUBLISH_OK in res.text, res
    assert host.wait_message(t, payload), f'host never received {payload!r}'
    assert host_payloads(host, t) == [payload.encode()]


# ---------------------------------------------------------------------- payload boundaries
@host_mqtt
@pytest.mark.parametrize('size', [1, 2, 63, 64, 100, 150])
def test_payload_sizes(observed, size):
    pnet, host, t = observed
    payload = token('p', size) if size >= 12 else 'x' * size
    res = publish(pnet, t, payload, 1)
    assert PUBLISH_OK in res.text, res
    assert host.wait_message(t, payload), f'host never received the {size}-byte payload'
    assert host_payloads(host, t) == [payload.encode()]


@pytest.mark.negative
@host_mqtt
@pytest.mark.parametrize('offset', [None, -8, -2, 0, 2, 8, 40, 200, 700],
                         ids=['empty', 'limit-8', 'limit-2', 'limit', 'limit+2', 'limit+8', 'limit+40',
                              'limit+200', 'limit+700'])
def test_payload_limit_never_truncated(observed, offset):
    """Around the shell line limit a publish is either exact or rejected - never a cut-off payload."""
    pnet, host, t = observed
    limit = max_payload(t)
    size = 0 if offset is None else limit + offset
    payload = ''.join(chr(97 + i % 26) for i in range(size))
    res = publish(pnet, t, payload, 1, timeout=60)
    time.sleep(2)
    got = host_payloads(host, t)
    accepted = PUBLISH_OK in res.text
    assert all(p == payload.encode() for p in got), f'host received a different payload: {got}'
    if offset is not None and offset <= -8:
        assert accepted and got, f'{size}-byte payload fits the line buffer but was not delivered\n{res}'
    elif offset is not None and offset >= 40:
        assert not accepted and not got, f'{size}-byte payload exceeds the line buffer but was accepted\n{res}'
    else:
        assert accepted == bool(got), f'success line and delivery disagree (accepted={accepted}, got={got})\n{res}'
    assert pnet.responsive()
    pnet.sh.check_fatal()


# ---------------------------------------------------------------------- QoS 1 acknowledgement
@pytest.mark.scope_id('MQTT-029')
@host_mqtt
def test_qos1_success_means_acked_and_delivered(observed, record_property):
    pnet, host, t = observed
    sent = [token('ack') for _ in range(5)]
    latencies = []
    for msg in sent:
        start = time.monotonic()
        res = publish(pnet, t, msg, 1)
        latencies.append(time.monotonic() - start)
        assert PUBLISH_OK in res.text and 'qos=1' in res.text, res
        assert 'PUBACK failed' not in res.text, res
        assert host.wait_message(t, msg, timeout=5), f'success printed but host never received {msg}'
    record_property('qos1_ack_latency_s', [round(x, 3) for x in latencies])
    assert [p.decode() for p in host_payloads(host, t)] == sent


# ---------------------------------------------------------------------- invalid QoS
@pytest.mark.negative
@pytest.mark.scope_id('MQTT-030')
@pytest.mark.scope_id('MQTT-008')
@host_mqtt
@pytest.mark.parametrize('qos', ['2', '-1', 'abc', '1.5', '99', '1x'],
                         ids=['two', 'negative', 'text', 'decimal', 'ninety_nine', 'trailing_text'])
def test_invalid_qos_then_recover(observed, qos):
    pnet, host, t = observed
    pub = pnet.run(f'pnet mqtt_publish {shell_argument(t)} rejected {qos}')
    sub = pnet.run(f'pnet mqtt_subscribe {shell_argument(t)} {qos}')
    for res in (pub, sub):
        assert 'Invalid qos, use 0 or 1' in res.text, res
    assert PUBLISH_OK not in pub.text and 'subscribe successful' not in sub.text
    time.sleep(1)
    assert not host_payloads(host, t), 'a publish with an invalid QoS reached the broker'
    msg = token('ok')
    assert PUBLISH_OK in publish(pnet, t, msg, 1).text
    assert host.wait_message(t, msg), 'publish does not work after the invalid QoS'


# ---------------------------------------------------------------------- keepalive
@pytest.mark.long_running
@pytest.mark.scope_id('MQTT-017')
@host_mqtt
def test_keepalive_120s_session_survives(mqtt: Pnet, mqtt_host_client, testbed):
    """An idle session must outlive the broker's keepalive window, so the DUT has to send PINGREQs."""
    t = topic(testbed, 'ka120')
    mqtt_host_client.subscribe(t, 1)
    time.sleep(3)
    mark = mqtt.sh.mark()
    time.sleep(KEEPALIVE_IDLE_S)
    idle = '\n'.join(mqtt.sh.lines_since(mark))
    assert 'MQTT background thread stopped' not in idle, f'session dropped while idle\n{idle[-2000:]}'
    assert 'MQTT poll error' not in idle, f'poll error while idle\n{idle[-2000:]}'
    msg = token('ka')
    mqtt.mqtt_publish(t, msg, 1)
    assert mqtt_host_client.wait_message(t, msg), 'publish after the idle period was not delivered'
    after = '\n'.join(mqtt.sh.lines_since(mark))
    assert 'MQTT background thread started' not in after, 'firmware silently reconnected instead of keeping the session'
