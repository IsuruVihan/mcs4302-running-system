"""MCS4302 Week 11 - simulated wristband (wearable) publishing over MQTT.

The wristband publishes one reading 5 times a second for 60 s:
    {"seq": 17, "t_ms": 1733565000123, "hr": 74, "acc": 9.81}
    seq   - reading number, 0, 1, 2, ...  (the phone uses it to find lost and duplicate readings)
    t_ms  - when the reading was taken (laptop clock, milliseconds)
    hr    - heart rate (beats per minute); it rises above 120 between 40 s and 46 s
    acc   - acceleration magnitude (m/s^2)

Its link to the broker goes through a small built-in "radio link" that this script cuts
for 10 s (from 20 s to 30 s), like a wristband losing its Wi-Fi/BLE connection.

Usage:
    pip install "paho-mqtt>=2.0,<3.0"   (needs Paho 2.x)
    python wearable_sim.py --qos 1
Options: --broker 127.0.0.1 --port 1883 --rate 5 --duration 60 --outage-at 20 --outage-len 10
         --topic mcs4302/w11/band/readings   (use --outage-len 0 for no outage)

You do not need to change this file.
"""
import argparse
import json
import math
import random
import socket
import threading
import time

import paho.mqtt.client as mqtt


# ---------------------------------------------------------------------------
#  A tiny TCP proxy that plays the role of the wristband's radio link.
#  cut(seconds) drops the connection and refuses new ones for that long.
# ---------------------------------------------------------------------------
class RadioLink:
    def __init__(self, broker_host, broker_port):
        self.broker = (broker_host, broker_port)
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(5)
        self.port = self.server.getsockname()[1]
        self.down_until = 0.0
        self.active = []
        self.lock = threading.Lock()
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def is_down(self):
        return time.time() < self.down_until

    def cut(self, seconds):
        self.down_until = time.time() + seconds
        with self.lock:
            for s in self.active:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                s.close()
            self.active.clear()

    def _accept_loop(self):
        while True:
            client, _ = self.server.accept()
            if self.is_down():
                client.close()          # link is down: refuse
                continue
            try:
                upstream = socket.create_connection(self.broker, timeout=5)
            except OSError:
                client.close()
                continue
            upstream.settimeout(None)
            with self.lock:
                self.active += [client, upstream]
            for a, b in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pipe, args=(a, b), daemon=True).start()

    @staticmethod
    def _pipe(src, dst):
        try:
            while True:
                data = src.recv(4096)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        for s in (src, dst):
            try:
                s.close()
            except OSError:
                pass


# ---------------------------------------------------------------------------
#  Counting MQTT packets on the wristband <-> broker link (from paho's log)
# ---------------------------------------------------------------------------
class PacketCounter:
    KINDS = ("PUBLISH", "PUBACK", "PUBREC", "PUBREL", "PUBCOMP")

    def __init__(self):
        self.counts = {k: 0 for k in self.KINDS}
        self.resent = 0
        self.publish_bytes = 0

    def on_log(self, client, userdata, level, buf):
        if not (buf.startswith("Sending ") or buf.startswith("Received ")):
            return
        kind = buf.split()[1]
        if kind in self.counts:
            self.counts[kind] += 1
        if buf.startswith("Sending PUBLISH"):
            if "(d1," in buf:
                self.resent += 1
            if buf.endswith("bytes)"):
                try:
                    self.publish_bytes += int(buf.rsplit("(", 1)[1].split()[0])
                except ValueError:
                    pass

    def total(self):
        return sum(self.counts.values())


def heart_rate(t, rng):
    base = 72 + 4 * math.sin(t / 7.0)
    if 40.0 <= t < 46.0:                 # a short burst of high heart rate
        base = 132
    return int(round(base + rng.uniform(-2, 2)))


def main():
    ap = argparse.ArgumentParser(description="MCS4302 Week 11 wristband simulator")
    ap.add_argument("--qos", type=int, choices=(0, 1, 2), required=True)
    ap.add_argument("--broker", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--topic", default="mcs4302/w11/band/readings")
    ap.add_argument("--rate", type=float, default=5.0, help="readings per second")
    ap.add_argument("--duration", type=float, default=60.0, help="seconds")
    ap.add_argument("--outage-at", type=float, default=20.0)
    ap.add_argument("--outage-len", type=float, default=10.0)
    ap.add_argument("--seed", type=int, default=11)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    link = RadioLink(args.broker, args.port)
    counter = PacketCounter()

    # Fixed client id + clean_session=False: after the link comes back, QoS 1/2 readings
    # that were not acknowledged (or were produced while offline) are sent again.
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="mcs4302-w11-band",
                         clean_session=False, protocol=mqtt.MQTTv311)
    client.on_log = counter.on_log
    client.reconnect_delay_set(min_delay=1, max_delay=1)
    client.max_queued_messages_set(0)    # no limit on readings waiting while offline
    state = {"up": False, "done": 0}
    client.on_connect = lambda c, u, f, rc, p: state.update(up=True)
    # on_publish fires when a reading is finished: sent (QoS 0), PUBACK (QoS 1) or PUBCOMP (QoS 2)
    client.on_publish = lambda c, u, mid, rc, p: state.update(done=state["done"] + 1)
    client.on_disconnect = lambda c, u, f, rc, p: state.update(up=False)

    client.connect("127.0.0.1", link.port, keepalive=5)
    client.loop_start()
    for _ in range(50):
        if state["up"]:
            break
        time.sleep(0.1)
    if not state["up"]:
        raise SystemExit(f"Could not reach the broker at {args.broker}:{args.port}. Is Mosquitto running?")

    n = int(args.duration * args.rate)
    period = 1.0 / args.rate
    print(f"Wristband: {n} readings at {args.rate:g}/s, QoS {args.qos}, topic {args.topic}")
    if args.outage_len > 0:
        print(f"Radio link outage from {args.outage_at:g} s to {args.outage_at + args.outage_len:g} s")

    start = time.time()
    outage_done = args.outage_len <= 0
    reported_back = False
    for seq in range(n):
        target = start + seq * period
        delay = target - time.time()
        if delay > 0:
            time.sleep(delay)
        t = time.time() - start
        if not outage_done and t >= args.outage_at:
            link.cut(args.outage_len)
            outage_done = True
            print(f"[{t:5.1f} s] link DOWN")
        if outage_done and not reported_back and args.outage_len > 0 and not link.is_down() and state["up"]:
            reported_back = True
            print(f"[{t:5.1f} s] link UP again")
        reading = {"seq": seq, "t_ms": int(time.time() * 1000),
                   "hr": heart_rate(t, rng), "acc": round(9.81 + rng.uniform(-0.3, 0.3), 2)}
        client.publish(args.topic, json.dumps(reading), qos=args.qos)

    # give queued QoS 1/2 readings time to drain
    for _ in range(100):
        time.sleep(0.1)
        if args.qos == 0 or state["done"] >= n:
            break
    time.sleep(1.0)
    client.loop_stop()
    client.disconnect()

    total = counter.total()
    print("\n=== Wristband summary ===")
    print(f"QoS                              : {args.qos}")
    print(f"Readings generated               : {n}")
    print(f"MQTT packets on wristband link   : {total}  " +
          ", ".join(f"{k} {v}" for k, v in counter.counts.items() if v))
    print(f"Packets per reading              : {total / n:.2f}")
    print(f"PUBLISH resent after the outage  : {counter.resent}")
    print(f"PUBLISH bytes sent               : {counter.publish_bytes}")


if __name__ == "__main__":
    main()
