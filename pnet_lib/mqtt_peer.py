"""Host-side MQTT client used to verify what the DUT publishes and to publish to it.

Optional: needs `pip install paho-mqtt` (v1 or v2). Tests that need it are skipped
when it is missing.
"""
from __future__ import annotations

import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path


def _code(reason) -> int:
    """paho 2.x passes ReasonCode objects, paho 1.x plain ints."""
    return int(getattr(reason, 'value', reason))


def port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout):
            return True
    except OSError:
        return False


class MosquittoBroker:
    """Mosquitto started (and stopped) by the suite. Reuses a broker that already listens."""

    def __init__(self, exe: str, conf: str, ports: list[int]):
        self.exe, self.conf, self.ports = exe, conf, ports
        self.proc: subprocess.Popen | None = None
        self.log: list[str] = []

    def start(self, timeout: float = 15) -> None:
        if all(port_open('127.0.0.1', p) for p in self.ports):
            return
        if any(port_open('127.0.0.1', p) for p in self.ports):
            raise RuntimeError(f'Some of ports {self.ports} are already in use by another process; '
                               'stop it so the suite can start mosquitto')
        if not Path(self.exe).exists():
            raise FileNotFoundError(f'mosquitto not found: {self.exe}')
        if not Path(self.conf).exists():
            raise FileNotFoundError(f'mosquitto config not found: {self.conf}')
        self.proc = subprocess.Popen([self.exe, '-c', self.conf, '-v'], stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True)
        threading.Thread(target=self._drain, daemon=True).start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f'mosquitto exited with {self.proc.returncode}:\n' + '\n'.join(self.log[-20:]))
            if all(port_open('127.0.0.1', p) for p in self.ports):
                return
            time.sleep(0.2)
        self.stop()
        raise TimeoutError(f'mosquitto did not listen on {self.ports}:\n' + '\n'.join(self.log[-20:]))

    def _drain(self) -> None:
        for line in self.proc.stdout:
            self.log.append(line.rstrip())

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


class MqttPeer:
    def __init__(self, host: str, port: int):
        import paho.mqtt.client as mqtt   # imported lazily so the suite runs without paho

        self._mqtt = mqtt
        kwargs = {}
        if hasattr(mqtt, 'CallbackAPIVersion'):          # paho-mqtt >= 2.0
            kwargs['callback_api_version'] = mqtt.CallbackAPIVersion.VERSION2
        self._client = mqtt.Client(client_id=f'pnet-host-{uuid.uuid4().hex[:6]}', **kwargs)
        self._cond = threading.Condition()
        self._connect_result = None
        self._subscription_results: dict[int, tuple[int, ...]] = {}
        self._client.on_message = self._on_message
        self._client.on_connect = self._on_connect
        self._client.on_subscribe = self._on_subscribe
        self.messages: list[tuple[str, bytes, int]] = []
        rc = self._client.connect(host, port, keepalive=30)
        if rc != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError(f'MQTT connect to {host}:{port} failed with code {rc}')
        self._client.loop_start()
        with self._cond:
            connected = self._cond.wait_for(lambda: self._connect_result is not None, timeout=10)
            result = self._connect_result
        if not connected:
            self.close()
            raise TimeoutError(f'MQTT broker {host}:{port} did not acknowledge the connection')
        if result != 0:
            self.close()
            raise ConnectionError(f'MQTT broker {host}:{port} rejected the connection with code {result}')

    def _on_connect(self, _client, _userdata, _flags, reason_code, _properties=None):
        with self._cond:
            self._connect_result = _code(reason_code)
            self._cond.notify_all()

    def _on_subscribe(self, _client, _userdata, mid, reason_codes, _properties=None):
        with self._cond:
            self._subscription_results[mid] = tuple(_code(code) for code in reason_codes)
            self._cond.notify_all()

    def _on_message(self, _client, _userdata, msg):
        with self._cond:
            self.messages.append((msg.topic, msg.payload, msg.qos))
            self._cond.notify_all()

    def subscribe(self, topic: str, qos: int = 1, timeout: float = 10) -> None:
        rc, mid = self._client.subscribe(topic, qos)
        if rc != self._mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f'MQTT subscribe to {topic!r} failed with code {rc}')
        with self._cond:
            acknowledged = self._cond.wait_for(
                lambda: mid in self._subscription_results, timeout=timeout)
            results = self._subscription_results.pop(mid, ())
        if not acknowledged:
            raise TimeoutError(f'MQTT broker did not acknowledge subscription to {topic!r}')
        if not results or any(code >= 128 for code in results):
            raise RuntimeError(f'MQTT broker rejected subscription to {topic!r}: {results}')

    def publish(self, topic: str, payload: str, qos: int = 1, retain: bool = False) -> None:
        info = self._client.publish(topic, payload, qos=qos, retain=retain)
        info.wait_for_publish(10)
        if not info.is_published():
            raise TimeoutError(f'MQTT publish to {topic!r} was not sent')

    def wait_message(self, topic: str, payload: str, timeout: float = 15) -> bool:
        with self._cond:
            return self._cond.wait_for(
                lambda: any(t == topic and p == payload.encode() for t, p, _ in self.messages), timeout)

    def messages_for_topic(self, topic: str) -> list[tuple[bytes, int]]:
        with self._cond:
            return [(payload, qos) for message_topic, payload, qos in self.messages
                    if message_topic == topic]

    def count(self, topic: str) -> int:
        with self._cond:
            return sum(1 for t, _, _ in self.messages if t == topic)

    def wait_for_count(self, topic: str, count: int, timeout: float = 15) -> bool:
        with self._cond:
            return self._cond.wait_for(
                lambda: sum(1 for t, _, _ in self.messages if t == topic) >= count, timeout)

    def clear(self) -> None:
        with self._cond:
            self.messages.clear()

    def close(self) -> None:
        try:
            self._client.disconnect()
        finally:
            self._client.loop_stop()
