"""SOCK (extended) - three-socket capacity, id validation, isolation, mixed TCP/UDP/MQTT slots, link loss.

Companion to test_05_multisocket.py. The firmware has socket ids 0-3 (id 0 is also the "default"
socket used by tcp_connect / tcp_tx / tcp_rx), but after Wi-Fi connects the DNS resolver keeps one of
its 4 slots, so only 3 sockets (TCP and UDP together) can be open at once; the next connect fails with
'No free socket slot (max 4)' / 'Failed to connect socket'. Each id N talks to the host peer on
tcp_base_port + N, so a message that shows up on the wrong peer is a routing bug.
"""
import time

import pytest

from pnet_lib.client import Pnet, token

pytestmark = [pytest.mark.functional, pytest.mark.requires('tcp_peer')]
local_peer = pytest.mark.requires('local_peer')

SUCCESS = ('successful', 'TEST_END')
BAD_IDS = ['-1', '4', '99', 'abc']
BAD_ID_NAMES = ['negative', 'four', 'ninety_nine', 'text']
CONNECT_FAILED = 'Failed to connect socket'

# command template -> text the firmware prints for a bad id
ID_COMMANDS = {
    'connect_id': ('pnet tcp_connect_id {sid} {ip} {port}', 'Invalid id'),
    'disconnect_id': ('pnet tcp_disconnect_id {sid}', 'Invalid id'),
    'tx_id': ('pnet tcp_tx_id {sid} PING', 'Invalid id'),
    'rx_id': ('pnet tcp_rx_id {sid}', 'Invalid id'),
    'tx_loop_id': ('pnet tcp_tx_loop_id {sid} 3 100 PING', 'Invalid arguments'),
}


@pytest.fixture
def ids(testbed):
    """Socket ids that can be open together (peer.usable_sockets, 3 on this firmware)."""
    return list(range(testbed.peer.usable_sockets))


@pytest.fixture
def all_open(online: Pnet, peer, tcp_addr, ids):
    for sid in ids:
        online.tcp_connect_id(sid, *tcp_addr(sid))
    return online


@pytest.fixture
def mixed_full(online: Pnet, peer, tcp_addr, udp_addr):
    """All usable slots in use: TCP ids 0-1 plus the UDP socket."""
    for sid in range(2):
        online.tcp_connect_id(sid, *tcp_addr(sid))
    online.udp_connect(*udp_addr(0))
    return online


def payload(sid: int, size: int = 0) -> str:
    return token(f's{sid}', size) if size >= 12 else str(sid) * max(size, 1)


def echo(pnet: Pnet, sid: int, peer=None, size: int = 0) -> str:
    msg = payload(sid, size)
    pnet.tcp_tx_id(sid, msg)
    if peer is not None:
        assert peer.tcp[sid].wait_received(msg.encode()), f'peer {sid} missed {msg}'
    pnet.tcp_rx_id(sid, msg)
    return msg


def udp_echo(pnet: Pnet, peer) -> None:
    msg = token('u')
    pnet.udp_tx(msg)
    if peer is not None:
        assert peer.udp[0].wait_received(msg.encode()), f'UDP peer missed {msg}'
    pnet.udp_rx(msg, timeout_ms=10000)


def assert_rejected(pnet: Pnet, res, expected: str) -> None:
    assert expected in res.text, res
    assert not [s for s in SUCCESS if s in res.text], res
    assert pnet.responsive()
    pnet.sh.check_fatal()


def assert_only_own(peer, sid: int, msgs: dict) -> None:
    got = bytes(peer.tcp[sid].received)
    assert msgs[sid].encode() in got, f'peer {sid} never got its own message'
    foreign = [m for s, m in msgs.items() if s != sid and m.encode() in got]
    assert not foreign, f'cross-talk on socket {sid}: {foreign}'


# ---------------------------------------------------------------------- open all three, tx/rx on each
@pytest.mark.scope_id('SOCK-001')
def test_three_tcp_sockets_connect_and_echo(online: Pnet, peer, tcp_addr):
    """Connect exactly three sockets (ids 0-2 -> peer ports base..base+2), one message per socket,
    and check each peer got only its own message and each socket gets its own echo back."""
    for sid in range(3):
        online.tcp_connect_id(sid, *tcp_addr(sid))
    msgs = {sid: payload(sid, 16) for sid in range(3)}
    for sid, msg in msgs.items():
        online.tcp_tx_id(sid, msg)
    if peer is not None:                                      # external peers cannot be inspected
        for sid, msg in msgs.items():
            assert peer.tcp[sid].wait_received(msg.encode()), f'peer {sid} missed {msg}'
            assert_only_own(peer, sid, msgs)
    for sid, msg in msgs.items():
        online.tcp_rx_id(sid, msg)


@pytest.mark.scope_id('SOCK-001')
@pytest.mark.parametrize('size', [1, 12, 64, 128, 200])      # bounded by the 255-char shell line
def test_all_sockets_echo_payload_sizes(all_open: Pnet, peer, ids, size):
    for sid in ids:
        echo(all_open, sid, peer, size)


@pytest.mark.scope_id('SOCK-001')
@pytest.mark.parametrize('order', [[0, 1, 2], [2, 1, 0], [0, 2, 1]],
                         ids=['ascending', 'descending', 'interleaved'])
def test_open_order_does_not_matter(online: Pnet, peer, tcp_addr, ids, order):
    for sid in order:
        online.tcp_connect_id(sid, *tcp_addr(sid))
    for sid in ids:
        echo(online, sid, peer)


@pytest.mark.scope_id('SOCK-001')
def test_send_on_all_then_collect_all(all_open: Pnet, peer, ids):
    for _ in range(5):
        msgs = {sid: payload(sid, 16) for sid in ids}
        for sid, msg in msgs.items():
            all_open.tcp_tx_id(sid, msg)
        for sid in reversed(ids):
            all_open.tcp_rx_id(sid, msgs[sid])


# ---------------------------------------------------------------------- fourth socket rejected
@pytest.mark.negative
@pytest.mark.scope_id('SOCK-002')
def test_fourth_tcp_socket_rejected(all_open: Pnet, tcp_addr, ids, peer):
    """The 4th slot belongs to the DNS resolver, so a 4th TCP id fails and the first three survive."""
    res = all_open.run(f'pnet tcp_connect_id 3 {tcp_addr(3)[0]} {tcp_addr(3)[1]}', 60)
    if 'TCP connect successful' in res.text:
        all_open.state.tcp_ids.add(3)
        pytest.fail('A 4th TCP socket was accepted while 3 sockets were open')
    assert CONNECT_FAILED in res.text, res
    assert all_open.responsive()
    for sid in ids:
        echo(all_open, sid, peer)


@pytest.mark.negative
@pytest.mark.scope_id('SOCK-002')
@local_peer
def test_fourth_socket_rejected_with_three_tcp(all_open: Pnet, udp_addr, ids, peer):
    res = all_open.run(f'pnet udp_connect {udp_addr(0)[0]} {udp_addr(0)[1]}')
    if 'UDP connect successful' in res.text:
        all_open.state.udp_open = True
        pytest.fail('A 4th socket (UDP) was accepted while 3 TCP sockets were open')
    assert all_open.responsive()
    for sid in ids:
        echo(all_open, sid, peer)


@pytest.mark.negative
@pytest.mark.scope_id('SOCK-002')
@local_peer
def test_fourth_socket_rejection_clears_when_a_slot_frees(all_open: Pnet, udp_addr, tcp_addr, ids, peer):
    res = all_open.run(f'pnet udp_connect {udp_addr(0)[0]} {udp_addr(0)[1]}')
    if 'UDP connect successful' in res.text:
        all_open.state.udp_open = True
        pytest.fail('A 4th socket (UDP) was accepted while 3 TCP sockets were open')
    all_open.tcp_disconnect_id(2)
    all_open.udp_connect(*udp_addr(0))            # the freed slot must now be usable
    udp_echo(all_open, peer)
    for sid in (0, 1):
        echo(all_open, sid, peer)


# ---------------------------------------------------------------------- invalid socket ids
@pytest.mark.negative
@pytest.mark.scope_id('SOCK-003')
@pytest.mark.parametrize('sid', BAD_IDS, ids=BAD_ID_NAMES)
@pytest.mark.parametrize('command', list(ID_COMMANDS))
def test_invalid_socket_id(initialized: Pnet, tcp_addr, command, sid):
    template, expected = ID_COMMANDS[command]
    ip, port = tcp_addr(0)
    assert_rejected(initialized, initialized.run(template.format(sid=sid, ip=ip, port=port)), expected)


@pytest.mark.negative
@pytest.mark.scope_id('SOCK-003')
def test_invalid_ids_leave_open_sockets_alone(online: Pnet, peer, tcp_addr):
    online.tcp_connect_id(0, *tcp_addr(0))
    online.tcp_connect_id(3, *tcp_addr(3))
    ip, port = tcp_addr(0)
    for sid in BAD_IDS:
        for template, expected in ID_COMMANDS.values():
            assert_rejected(online, online.run(template.format(sid=sid, ip=ip, port=port)), expected)
    echo(online, 0, peer)
    echo(online, 3, peer)


@pytest.mark.negative
@pytest.mark.scope_id('SOCK-003')
@pytest.mark.parametrize('sid', [0, 3])
@pytest.mark.parametrize('command', ['disconnect_id', 'tx_id', 'rx_id', 'tx_loop_id'])
def test_valid_id_that_is_not_open(initialized: Pnet, command, sid):
    template, _ = ID_COMMANDS[command]
    res = initialized.run(template.format(sid=sid, ip='', port=''))
    assert_rejected(initialized, res, 'not connected')


@pytest.mark.negative
@pytest.mark.scope_id('SOCK-003')
@pytest.mark.parametrize('sid', [0, 3])
def test_connect_on_an_open_id_rejected(online: Pnet, peer, tcp_addr, sid):
    online.tcp_connect_id(sid, *tcp_addr(sid))
    res = online.run(f'pnet tcp_connect_id {sid} {tcp_addr(sid)[0]} {tcp_addr(sid)[1]}')
    assert_rejected(online, res, 'Socket already connected')
    echo(online, sid, peer)                       # the original connection is untouched


# ---------------------------------------------------------------------- data isolation
@pytest.mark.scope_id('SOCK-004')
@local_peer
@pytest.mark.parametrize('order', ['ascending', 'descending'])
def test_push_reaches_only_its_own_socket(all_open: Pnet, peer, ids, order):
    for sid in ids:
        peer.tcp[sid].set_mode('silent')
    msgs = {sid: payload(sid, 16 + 8 * sid) for sid in ids}
    for sid in (ids if order == 'ascending' else reversed(ids)):
        peer.tcp[sid].push(msgs[sid].encode())
    for sid in ids:
        res = all_open.tcp_rx_id(sid, msgs[sid])
        foreign = [m for s, m in msgs.items() if s != sid and m in res.text]
        assert not foreign, f'socket {sid} received data meant for another socket: {foreign}'


@pytest.mark.scope_id('SOCK-004')
@local_peer
@pytest.mark.parametrize('order', ['ascending', 'descending'])
def test_transmit_reaches_only_its_own_peer(all_open: Pnet, peer, ids, order):
    seq = ids if order == 'ascending' else ids[::-1]
    msgs = {}
    for rnd in range(3):
        for sid in seq:
            msgs[sid] = payload(sid, 20 + rnd)
            all_open.tcp_tx_id(sid, msgs[sid])
        for sid in ids:
            assert peer.tcp[sid].wait_received(msgs[sid].encode())
            all_open.tcp_rx_id(sid, msgs[sid])
    for sid in ids:
        assert_only_own(peer, sid, msgs)


@pytest.mark.scope_id('SOCK-004')
@local_peer
@pytest.mark.parametrize('size', [12, 64, 128, 200])
def test_isolation_across_payload_sizes(all_open: Pnet, peer, ids, size):
    msgs = {sid: payload(sid, size) for sid in ids}
    for sid, msg in msgs.items():
        all_open.tcp_tx_id(sid, msg)
    for sid in ids:
        assert peer.tcp[sid].wait_received(msgs[sid].encode())
        assert_only_own(peer, sid, msgs)
        all_open.tcp_rx_id(sid, msgs[sid])


# ---------------------------------------------------------------------- close one, others survive
@pytest.mark.scope_id('SOCK-005')
@pytest.mark.parametrize('victim', [0, 1, 2])
def test_close_one_others_survive(all_open: Pnet, peer, tcp_addr, ids, victim):
    all_open.tcp_disconnect_id(victim)
    stale = all_open.run(f'pnet tcp_tx_id {victim} {token("gone")}')
    assert 'TCP send successful' not in stale.text, 'Closed socket still sends'
    for sid in ids:
        if sid != victim:
            echo(all_open, sid, peer)
    all_open.tcp_connect_id(victim, *tcp_addr(victim))       # its slot is reusable
    echo(all_open, victim, peer)


@pytest.mark.scope_id('SOCK-005')
@pytest.mark.parametrize('victims', [(0, 1), (1, 2), (0, 2)], ids=['0-1', '1-2', '0-2'])
def test_close_two_others_survive(all_open: Pnet, peer, ids, victims):
    for sid in victims:
        all_open.tcp_disconnect_id(sid)
    for sid in ids:
        if sid not in victims:
            echo(all_open, sid, peer)


# ---------------------------------------------------------------------- close all, reopen all
@pytest.mark.scope_id('SOCK-006')
@pytest.mark.parametrize('order', ['ascending', 'descending'])
def test_close_all_reopen_all(all_open: Pnet, peer, tcp_addr, ids, order):
    seq = ids if order == 'ascending' else ids[::-1]
    for _ in range(3):
        for sid in seq:
            all_open.tcp_disconnect_id(sid)
        for sid in ids:
            stale = all_open.run(f'pnet tcp_tx_id {sid} {token("gone")}')
            assert 'TCP send successful' not in stale.text, f'Socket {sid} still sends after close'
        for sid in seq:
            all_open.tcp_connect_id(sid, *tcp_addr(sid))
        for sid in ids:
            echo(all_open, sid, peer)


@pytest.mark.scope_id('SOCK-006')
@local_peer
def test_reopen_ids_on_rotated_peers(all_open: Pnet, peer, tcp_addr, ids):
    """A slot id is not tied to an endpoint: after reopening, id N may point at peer N+1."""
    for sid in ids:
        all_open.tcp_disconnect_id(sid)
    for sid in ids:
        all_open.tcp_connect_id(sid, *tcp_addr((sid + 1) % len(ids)))
    for sid in ids:
        target = (sid + 1) % len(ids)
        msg = payload(sid, 16)
        all_open.tcp_tx_id(sid, msg)
        assert peer.tcp[target].wait_received(msg.encode()), f'id {sid} did not reach peer {target}'
        all_open.tcp_rx_id(sid, msg)


# ---------------------------------------------------------------------- mixed socket types
def test_mixed_two_tcp_and_udp_all_work(mixed_full: Pnet, peer, udp_addr):
    for sid in range(2):
        echo(mixed_full, sid, peer)
    udp_echo(mixed_full, peer)


@pytest.mark.negative
@local_peer
def test_mixed_third_tcp_rejected(mixed_full: Pnet, peer, tcp_addr, udp_addr):
    res = mixed_full.run(f'pnet tcp_connect_id 2 {tcp_addr(2)[0]} {tcp_addr(2)[1]}', 60)
    if 'TCP connect successful' in res.text:
        mixed_full.state.tcp_ids.add(2)
        pytest.fail('A 4th socket (TCP id 2) was accepted while 2 TCP + UDP were open')
    assert CONNECT_FAILED in res.text, res
    assert mixed_full.responsive()
    for sid in range(2):
        echo(mixed_full, sid, peer)
    udp_echo(mixed_full, peer)


@local_peer
def test_mixed_udp_close_frees_a_tcp_slot(mixed_full: Pnet, peer, tcp_addr, udp_addr):
    mixed_full.udp_disconnect()
    mixed_full.tcp_connect_id(2, *tcp_addr(2))
    for sid in range(3):
        echo(mixed_full, sid, peer)
    res = mixed_full.run(f'pnet udp_connect {udp_addr(0)[0]} {udp_addr(0)[1]}')
    if 'UDP connect successful' in res.text:
        mixed_full.state.udp_open = True
        pytest.fail('UDP was accepted while three TCP sockets were open')


@local_peer
def test_mixed_tcp_close_frees_a_slot_for_tcp_again(mixed_full: Pnet, peer, tcp_addr, udp_addr):
    mixed_full.tcp_disconnect_id(1)
    mixed_full.tcp_connect_id(1, *tcp_addr(1))
    for sid in range(2):
        echo(mixed_full, sid, peer)
    udp_echo(mixed_full, peer)


@pytest.mark.requires('mqtt', 'host_mqtt')
def test_mixed_tcp_udp_and_mqtt(online: Pnet, peer, tcp_addr, udp_addr, mqtt_host_client, testbed):
    """TCP + UDP + MQTT fill the three usable slots (the MQTT connection is a TCP socket too)."""
    online.tcp_connect_id(0, *tcp_addr(0))
    online.udp_connect(*udp_addr(0))
    t = f'{testbed.mqtt.topic_prefix}/sockets/{token("t")[-8:]}'
    mqtt_host_client.subscribe(t, 1)
    online.mqtt_connect(testbed.mqtt.host, testbed.mqtt.port, f'{testbed.mqtt.client_id}-sock')
    msg = token('mix')
    online.mqtt_publish(t, msg, 1)
    assert mqtt_host_client.wait_message(t, msg), 'MQTT publish lost while TCP + UDP were open'
    echo(online, 0, peer)
    udp_echo(online, peer)


def test_default_socket_is_slot_zero(online: Pnet, peer, tcp_addr):
    online.tcp_connect(*tcp_addr(0))
    res = online.run(f'pnet tcp_connect_id 0 {tcp_addr(0)[0]} {tcp_addr(0)[1]}')
    assert_rejected(online, res, 'Socket already connected')
    msg = token('def')
    online.tcp_tx_id(0, msg)                                  # id 0 reaches the default connection
    online.tcp_rx(msg)
    online.tcp_connect_id(1, *tcp_addr(1))                    # other ids are independent of it
    echo(online, 1, peer)
    online.tcp_disconnect()
    online.tcp_connect_id(0, *tcp_addr(0))                    # the default slot is free again
    echo(online, 0, peer)


# ---------------------------------------------------------------------- link loss
@pytest.mark.recovery
@pytest.mark.scope_id('SOCK-012')
@pytest.mark.parametrize('ps', [0, 1], ids=['ps_off', 'ps_on'])
@pytest.mark.parametrize('layout', ['tcp3', 'tcp2_udp'])
def test_wifi_loss_invalidates_every_socket(online: Pnet, peer, tcp_addr, udp_addr, testbed, ids, ps, layout):
    tcp_ids = ids if layout == 'tcp3' else ids[:2]

    def open_all():
        for sid in tcp_ids:
            online.tcp_connect_id(sid, *tcp_addr(sid))
        if layout == 'tcp2_udp':
            online.udp_connect(*udp_addr(0))

    open_all()
    online.ps(ps)
    for sid in tcp_ids:
        echo(online, sid, peer)
    online.iface_down()
    online.iface_up()
    online.connect(testbed.wifi.ssid, testbed.wifi.psk, timeout=testbed.wifi.connect_timeout_s,
                   post_connect_delay_s=testbed.wifi.post_connect_delay_s)
    for sid in tcp_ids:
        stale = online.run(f'pnet tcp_tx_id {sid} {token("stale")}')
        assert 'TCP send successful' not in stale.text, f'Socket {sid} still sends after link loss'
    if layout == 'tcp2_udp':
        stale = online.run(f'pnet udp_tx {token("stale")}')
        assert 'UDP send successful' not in stale.text, 'UDP socket still sends after link loss'
    for sid in tcp_ids:                                       # free slots if the firmware kept them
        online.run(f'pnet tcp_disconnect_id {sid}')
    online.run('pnet udp_disconnect')
    open_all()
    for sid in tcp_ids:
        echo(online, sid, peer)
    if layout == 'tcp2_udp':
        udp_echo(online, peer)


# ---------------------------------------------------------------------- DNS and power save
@pytest.mark.scope_id('SOCK-009')
@pytest.mark.parametrize('mode', ['sync', 'async'])
def test_dns_while_three_sockets_open(all_open: Pnet, peer, testbed, ids, mode):
    assert all_open.resolve(testbed.dns.host, mode)
    for sid in ids:
        echo(all_open, sid, peer)


@pytest.mark.power
@pytest.mark.scope_id('SOCK-013')
@pytest.mark.parametrize('mode', ['sync', 'async'])
def test_three_sockets_and_dns_across_ps_transitions(all_open: Pnet, peer, testbed, ids, mode):
    for ps in (1, 0, 1, 0):
        all_open.ps(ps)
        if ps:
            time.sleep(testbed.ps.idle_before_wake_s)
        for sid in ids:
            echo(all_open, sid, peer)
        assert all_open.resolve(testbed.dns.host, mode)


@pytest.mark.power
@pytest.mark.scope_id('SOCK-013')
@local_peer
def test_inbound_push_wakes_all_sockets_in_ps(all_open: Pnet, peer, testbed, ids):
    for sid in ids:
        peer.tcp[sid].set_mode('silent')
    all_open.ps(1)
    time.sleep(testbed.ps.idle_before_wake_s)
    msgs = {sid: payload(sid, 16) for sid in ids}
    for sid, msg in msgs.items():
        peer.tcp[sid].push(msg.encode())
    for sid in ids:
        all_open.tcp_rx_id(sid, msgs[sid])
