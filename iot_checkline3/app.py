# -*- coding: utf-8 -*-
from flask import Flask, render_template, request, jsonify
from flask_socketio import SocketIO
import heapq
import json
import time
import threading
import paho.mqtt.client as mqtt

app = Flask(__name__)
app.config["SECRET_KEY"] = "iot-secret-key"

socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

# =========================
# MQTT CONFIG
# =========================
BROKER = "localhost"
PORT = 1883
TOPIC_UP = "iot/+/up"
MQTT_KEEPALIVE = 60
OFFLINE_TIMEOUT = 10

# publish xuong ESP32
TOPIC_DOWN_TEMPLATE = "iot/node{node_id}/down"

REAL_CLUSTER_BY_NODE = {
    "1": "1.1",
    "2": "2.1",
    "3": "3.1",
    "4": "4.1",
    "5": "5.1",
}
REAL_CLUSTERS = set(REAL_CLUSTER_BY_NODE.values())

# =========================
# MAP / ROUTE CONFIG
# =========================
GRAPH = {
    "1.1": [
        {"to": "1.2", "arrow": "1b", "cost": 5},
        {"to": "4.2", "arrow": "4a", "cost": 7},
        {"to": "exit1", "arrow": "1e", "cost": 4},
    ],
    "1.2": [
        {"to": "1.1", "arrow": "1a", "cost": 5},
        {"to": "2.1", "arrow": "2a", "cost": 7},
        {"to": "exit1", "arrow": "1f", "cost": 4},
    ],
    "2.1": [
        {"to": "1.2", "arrow": "1c", "cost": 7},
        {"to": "2.2", "arrow": "2d", "cost": 4},
        {"to": "3.2", "arrow": "2c", "cost": 6},
    ],
    "2.2": [
        {"to": "2.1", "arrow": "2b", "cost": 4},
        {"to": "3.2", "arrow": "2c", "cost": 7},
        {"to": "2.3", "arrow": "2f", "cost": 4},
    ],
    "2.3": [
        {"to": "2.2", "arrow": "2e", "cost": 4},
        {"to": "5.2", "arrow": "5e", "cost": 7},
        {"to": "exit3", "arrow": "5f", "cost": 8},
    ],
    "3.1": [
        {"to": "3.2", "arrow": "3c", "cost": 4},
        {"to": "3.3", "arrow": "3d", "cost": 4},
        {"to": "4.2", "arrow": "4c", "cost": 5},
        {"to": "4.3", "arrow": "4d", "cost": 5},
    ],
    "3.2": [
        {"to": "2.1", "arrow": "2b", "cost": 6},
        {"to": "2.2", "arrow": "2d", "cost": 7},
        {"to": "3.1", "arrow": "3b", "cost": 4},
        {"to": "3.3", "arrow": "3d", "cost": 4},
    ],
    "3.3": [
        {"to": "3.1", "arrow": "3b", "cost": 4},
        {"to": "3.2", "arrow": "3c", "cost": 7},
        {"to": "3.4", "arrow": "3f", "cost": 5},
    ],
    "3.4": [
        {"to": "3.3", "arrow": "3e", "cost": 4},
        {"to": "5.1", "arrow": "5b", "cost": 6},
        {"to": "5.2", "arrow": "5c", "cost": 6},
    ],
    "4.1": [
        {"to": "4.2", "arrow": "4b", "cost": 2},
    ],
    "4.2": [
        {"to": "1.1", "arrow": "1d", "cost": 7},
        {"to": "3.1", "arrow": "3a", "cost": 5},
        {"to": "4.3", "arrow": "4d", "cost": 4},
    ],
    "4.3": [
        {"to": "3.1", "arrow": "3a", "cost": 5},
        {"to": "4.2", "arrow": "4c", "cost": 4},
        {"to": "4.4", "arrow": "4g", "cost": 4},
        {"to": "4.5", "arrow": "4f", "cost": 5},
    ],
    "4.4": [
        {"to": "4.3", "arrow": "4e", "cost": 4},
        {"to": "4.5", "arrow": "4f", "cost": 3},
        {"to": "5.1", "arrow": "5a", "cost": 6},
    ],
    "4.5": [
        {"to": "exit2", "arrow": "4k", "cost": 2},
        {"to": "4.4", "arrow": "4g", "cost": 3},
        {"to": "4.3", "arrow": "4e", "cost": 3},
    ],
    "5.1": [
        {"to": "3.4", "arrow": "3g", "cost": 6},
        {"to": "4.4", "arrow": "4h", "cost": 6},
        {"to": "5.2", "arrow": "5c", "cost": 4},
    ],
    "5.2": [
        {"to": "exit3", "arrow": "5f", "cost": 8},
        {"to": "2.3", "arrow": "2g", "cost": 7},
        {"to": "3.4", "arrow": "3g", "cost": 6},
        {"to": "5.1", "arrow": "5b", "cost": 4},
    ],
    "exit1": [],
    "exit2": [],
    "exit3": [],
}

CLUSTERS = [
    "1.1", "1.2",
    "2.1", "2.2", "2.3",
    "3.1", "3.2", "3.3", "3.4",
    "4.1", "4.2", "4.3", "4.4", "4.5",
    "5.1", "5.2",
]

EXITS = {"exit1", "exit2", "exit3"}
DANGER_THRESHOLD = 40

# =========================
# LIVE SENSOR STORE
# =========================
sensor_lock = threading.Lock()
latest_sensor_data = {
    cluster: {
        "cluster_id": cluster,
        "node_id": None,
        "temp": None,
        "hum": None,
        "gas": None,
        "people": 0,
        "status": "OFFLINE" if cluster in REAL_CLUSTERS else "SAFE",
        "source": "real" if cluster in REAL_CLUSTERS else "fake",
        "last_update": 0,
    }
    for cluster in CLUSTERS
}

# MODE THUC TE CUA TUNG CUM, DUOC FRONTEND CAP NHAT
# realtime | simu
cluster_modes = {
    "1.1": "realtime",
    "1.2": "simu",
    "2.1": "realtime",
    "2.2": "simu",
    "2.3": "simu",
    "3.1": "realtime",
    "3.2": "simu",
    "3.3": "simu",
    "3.4": "simu",
    "4.1": "realtime",
    "4.2": "simu",
    "4.3": "simu",
    "4.4": "simu",
    "4.5": "simu",
    "5.1": "realtime",
    "5.2": "simu",
}

mqtt_client = None
last_published_leds_by_node = {str(i): tuple() for i in range(1, 6)}


def get_cluster_mode(cluster_id: str) -> str:
    return str(cluster_modes.get(cluster_id, "simu")).lower()


def is_cluster_realtime(cluster_id: str) -> bool:
    return get_cluster_mode(cluster_id) == "realtime"


def classify_status(temp, gas):
    try:
        t = float(temp)
    except (TypeError, ValueError):
        t = 0

    try:
        g = float(gas)
    except (TypeError, ValueError):
        g = 0

    if t >= 45 or g >= 100:
        return "FIRE"
    if t >= 40 or g >= 80:
        return "DANGER"
    if t >= 35:
        return "WARNING"
    return "SAFE"


def resolve_real_cluster(node_id, cluster_id):
    cluster_id = str(cluster_id).strip() if cluster_id is not None else ""
    node_id = str(node_id).strip() if node_id is not None else ""

    if cluster_id in REAL_CLUSTERS:
        return cluster_id

    return REAL_CLUSTER_BY_NODE.get(node_id)


def shortest_path_to_any_exit(graph: dict, start: str, blocked: set[str]):
    if start in EXITS:
        return None

    pq = [(0, start, [start], [])]
    best_cost = {start: 0}

    while pq:
        total_cost, node, path, arrows = heapq.heappop(pq)

        if node in EXITS:
            return {
                "cost": total_cost,
                "path": path,
                "arrows": arrows,
                "exit": node,
            }

        if total_cost > best_cost.get(node, float("inf")):
            continue

        for edge in graph.get(node, []):
            nxt = edge["to"]

            if nxt in blocked and nxt != start:
                continue

            new_cost = total_cost + edge["cost"]
            if new_cost < best_cost.get(nxt, float("inf")):
                best_cost[nxt] = new_cost
                heapq.heappush(
                    pq,
                    (
                        new_cost,
                        nxt,
                        path + [nxt],
                        arrows + [edge["arrow"]],
                    ),
                )

    return None


def shortest_path_with_penalty(graph: dict, start: str, blocked: set[str], cluster_meta: dict):
    if start in EXITS:
        return None

    pq = [(0, start, [start], [])]
    best_cost = {start: 0}

    while pq:
        total_cost, node, path, arrows = heapq.heappop(pq)

        if node in EXITS:
            return {
                "cost": total_cost,
                "path": path,
                "arrows": arrows,
                "exit": node,
            }

        if total_cost > best_cost.get(node, float("inf")):
            continue

        for edge in graph.get(node, []):
            nxt = edge["to"]
            penalty = 0

            if nxt in blocked and nxt != start:
                meta = cluster_meta.get(nxt, {})
                temp = float(meta.get("temp", 0) or 0)
                gas = float(meta.get("gas", 0) or 0)
                penalty = 1000 + (temp * 2) + gas

            new_cost = total_cost + edge["cost"] + penalty

            if new_cost < best_cost.get(nxt, float("inf")):
                best_cost[nxt] = new_cost
                heapq.heappush(
                    pq,
                    (
                        new_cost,
                        nxt,
                        path + [nxt],
                        arrows + [edge["arrow"]],
                    ),
                )

    return None


def split_leds_by_node(active_leds):
    leds_by_node = {str(i): [] for i in range(1, 6)}

    for led in active_leds:
        if not led:
            continue
        node_id = str(led)[0]
        if node_id in leds_by_node:
            leds_by_node[node_id].append(led)

    for node_id in leds_by_node:
        leds_by_node[node_id] = sorted(set(leds_by_node[node_id]))

    return leds_by_node


def publish_led_commands(active_leds):
    global mqtt_client, last_published_leds_by_node

    leds_by_node = split_leds_by_node(active_leds)

    for node_id, leds in leds_by_node.items():
        normalized_leds = tuple(sorted(set(leds)))

        # Khong publish neu danh sach LED cua node khong doi
        if last_published_leds_by_node.get(node_id, tuple()) == normalized_leds:
            continue

        topic = TOPIC_DOWN_TEMPLATE.format(node_id=node_id)
        payload = {
            "node_id": node_id,
            "active_leds": list(normalized_leds),
            "updated_at": int(time.time())
        }
        payload_str = json.dumps(payload, ensure_ascii=False)

        ok = False
        if mqtt_client is not None and mqtt_client.is_connected():
            info = mqtt_client.publish(topic, payload_str)
            ok = (info.rc == mqtt.MQTT_ERR_SUCCESS)

        if ok:
            last_published_leds_by_node[node_id] = normalized_leds

        print(f"[MQTT DOWN] topic={topic}")
        print(f"[MQTT DOWN] payload={payload_str}")
        print(f"[MQTT DOWN] status={'OK' if ok else 'FAIL'}")


def print_active_leds_to_terminal(blocked_clusters, active_leds, routes):
    print("\n" + "=" * 72)
    print("[EVACUATION RESULT]")

    if blocked_clusters:
        print("Blocked clusters :", ", ".join(blocked_clusters))
    else:
        print("Blocked clusters : none")

    if active_leds:
        print("Active LEDs      :", ", ".join(active_leds))
    else:
        print("Active LEDs      : none")

    print("-" * 72)
    print("Routes:")
    if not routes:
        print("  No evacuation route needed.")
    else:
        for cluster in CLUSTERS:
            route = routes.get(cluster)
            if not route:
                continue

            if route["status"] == "unreachable":
                print(f"  {cluster}: UNREACHABLE")
            else:
                path_str = " -> ".join(route["path"])
                leds_str = ", ".join(route["arrows"]) if route["arrows"] else "none"
                print(
                    f"  {cluster}: exit={route['exit']}, "
                    f"cost={route['cost']}, "
                    f"status={route['status']}, "
                    f"path={path_str}, "
                    f"leds={leds_str}"
                )
    print("=" * 72 + "\n")


def build_evacuation_data(risk_levels: dict, cluster_statuses: dict = None, cluster_meta: dict = None):
    cluster_statuses = cluster_statuses or {}
    cluster_meta = cluster_meta or {}

    blocked = set()

    danger_statuses = {"danger", "fire", "nguy hiem", "chay"}
    offline_statuses = {"offline", "mat ket noi"}

    for cluster in CLUSTERS:
        level = float(risk_levels.get(cluster, 0) or 0)
        status = str(cluster_statuses.get(cluster, "")).lower()

        if level >= DANGER_THRESHOLD:
            blocked.add(cluster)
        elif status in danger_statuses:
            blocked.add(cluster)
        elif status in offline_statuses and is_cluster_realtime(cluster):
            blocked.add(cluster)

    if not blocked:
        payload = {
            "danger_threshold": DANGER_THRESHOLD,
            "blocked_clusters": [],
            "active_leds": [],
            "routes": {},
        }
        print_active_leds_to_terminal([], [], {})
        publish_led_commands([])
        return payload

    routes = {}
    active_leds = set()

    for cluster in CLUSTERS:
        local_blocked = set(blocked)
        local_blocked.discard(cluster)

        result = shortest_path_to_any_exit(GRAPH, cluster, local_blocked)

        people = int(float(cluster_meta.get(cluster, {}).get("people", 0) or 0))
        if result is None and people > 0:
            result = shortest_path_with_penalty(GRAPH, cluster, local_blocked, cluster_meta)

        if result is None:
            routes[cluster] = {
                "status": "unreachable",
                "cost": None,
                "path": [],
                "arrows": [],
                "exit": None,
            }
        else:
            routes[cluster] = {
                "status": "danger" if cluster in blocked else "ok",
                "cost": result["cost"],
                "path": result["path"],
                "arrows": result["arrows"],
                "exit": result["exit"],
            }
            active_leds.update(result["arrows"])

    payload = {
        "danger_threshold": DANGER_THRESHOLD,
        "blocked_clusters": sorted(blocked),
        "active_leds": sorted(active_leds),
        "routes": routes,
    }

    print_active_leds_to_terminal(
        blocked_clusters=payload["blocked_clusters"],
        active_leds=payload["active_leds"],
        routes=payload["routes"],
    )
    publish_led_commands(payload["active_leds"])
    return payload


def recompute_and_publish_evacuation():
    with sensor_lock:
        auto_cluster_statuses = {}
        auto_cluster_meta = {}

        for cluster, item in latest_sensor_data.items():
            meta = dict(item)
            auto_cluster_meta[cluster] = meta

            status = str(meta.get("status", "SAFE")).upper()
            source = str(meta.get("source", "")).lower()
            last_update = int(meta.get("last_update", 0) or 0)

            if source != "real":
                auto_cluster_statuses[cluster] = status
                continue

            # Cum real nhung dang o simu -> backend khong tinh offline
            if not is_cluster_realtime(cluster):
                if status == "OFFLINE":
                    auto_cluster_statuses[cluster] = "SAFE"
                else:
                    auto_cluster_statuses[cluster] = status
                continue

            # Cum realtime that su
            if last_update == 0 and status == "OFFLINE":
                auto_cluster_statuses[cluster] = "OFFLINE"
            else:
                auto_cluster_statuses[cluster] = status

    auto_risk_levels = {
        cluster: (
            100 if auto_cluster_statuses.get(cluster, "SAFE") in {"DANGER", "FIRE"} else 0
        )
        for cluster in CLUSTERS
    }

    print("[AUTO EVAC] statuses =", auto_cluster_statuses)
    print("[AUTO EVAC] cluster_modes =", cluster_modes)

    return build_evacuation_data(
        risk_levels=auto_risk_levels,
        cluster_statuses=auto_cluster_statuses,
        cluster_meta=auto_cluster_meta,
    )


def emit_cluster_update(cluster_id, payload):
    print(
        f"[EMIT] cluster={cluster_id}, "
        f"status={payload.get('status')}, "
        f"temp={payload.get('temp')}, "
        f"gas={payload.get('gas')}, "
        f"last_update={payload.get('last_update')}"
    )

    socketio.emit("cluster_update", {
        "clusterId": cluster_id,
        "temp": payload.get("temp"),
        "humi": payload.get("hum"),
        "gas": payload.get("gas"),
        "people": payload.get("people", 0),
        "status": payload.get("status"),
        "source": payload.get("source", "real"),
        "node_id": payload.get("node_id"),
        "updateTime": payload.get("last_update"),
        "mode": get_cluster_mode(cluster_id),
    })


def emit_initial_real_data():
    with sensor_lock:
        for cluster_id, payload in latest_sensor_data.items():
            if payload["source"] == "real":
                emit_cluster_update(cluster_id, payload)


def on_connect(client, userdata, flags, reason_code, properties):
    print(f"[MQTT] Connected with rc={reason_code}")
    client.subscribe(TOPIC_UP)
    print(f"[MQTT] Subscribed to: {TOPIC_UP}")


def on_message(client, userdata, msg):
    print("=" * 50)
    print(f"Topic: {msg.topic}")

    try:
        payload = msg.payload.decode("utf-8")
        data = json.loads(payload)

        node_id = str(data.get("node_id", "")).strip()
        cluster_id = str(data.get("cluster_id", "")).strip()
        temp = data.get("temp", None)
        hum = data.get("hum", None)
        gas = data.get("gas", None)

        real_cluster = resolve_real_cluster(node_id, cluster_id)
        if not real_cluster:
            print("[MQTT] Bo qua vi khong map duoc node -> cum that")
            return

        status = classify_status(temp, gas)
        now_ts = int(time.time())

        with sensor_lock:
            latest_sensor_data[real_cluster].update({
                "cluster_id": real_cluster,
                "node_id": node_id,
                "temp": temp,
                "hum": hum,
                "gas": gas,
                "people": latest_sensor_data[real_cluster].get("people", 0),
                "status": status,
                "source": "real",
                "last_update": now_ts,
            })
            payload_to_emit = dict(latest_sensor_data[real_cluster])

        print(f"Node ID   : {node_id}")
        print(f"Cluster ID: {real_cluster}")
        print(f"Temp      : {temp}")
        print(f"Hum       : {hum}")
        print(f"Gas       : {gas}")
        print(f"Status    : {status}")
        print(f"Raw JSON  : {payload}")

        emit_cluster_update(real_cluster, payload_to_emit)
        recompute_and_publish_evacuation()

    except Exception as e:
        print("[ERROR] Loi khi xu ly payload:", e)
        print("Raw payload:", msg.payload)


def mqtt_worker():
    global mqtt_client

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    mqtt_client = client
    client.on_connect = on_connect
    client.on_message = on_message

    while True:
        try:
            client.connect(BROKER, PORT, MQTT_KEEPALIVE)
            print("[SYSTEM] MQTT receiver is running...")
            client.loop_forever()
        except Exception as e:
            print("[MQTT] Mat ket noi, thu lai sau 3 giay:", e)
            time.sleep(3)


def offline_monitor():
    while True:
        now = time.time()
        emits = []
        need_recompute = False

        with sensor_lock:
            for cluster_id in REAL_CLUSTERS:
                # Chi xu ly offline cho cum dang realtime
                if not is_cluster_realtime(cluster_id):
                    continue

                item = latest_sensor_data[cluster_id]
                last_update = item.get("last_update", 0)

                if last_update == 0:
                    continue

                delta = now - last_update

                if delta > OFFLINE_TIMEOUT and item.get("status") != "OFFLINE":
                    print(f"[OFFLINE] {cluster_id} -> OFFLINE, delta={delta:.1f}s")
                    item["status"] = "OFFLINE"
                    emits.append((cluster_id, dict(item)))
                    need_recompute = True

        for cluster_id, payload in emits:
            emit_cluster_update(cluster_id, payload)

        if need_recompute:
            recompute_and_publish_evacuation()

        time.sleep(2)


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/api/evacuation", methods=["POST"])
def api_evacuation():
    data = request.get_json(silent=True) or {}

    risk_levels = data.get("risk_levels", {}) or {}
    cluster_statuses = data.get("cluster_statuses", {}) or {}
    cluster_meta = data.get("cluster_meta", {}) or {}
    incoming_modes = data.get("cluster_modes", {}) or {}

    # Frontend co the gui mode kem theo request nay
    if incoming_modes:
        for cluster, mode in incoming_modes.items():
            if cluster in CLUSTERS:
                cluster_modes[cluster] = str(mode).lower()

    result = build_evacuation_data(
        risk_levels=risk_levels,
        cluster_statuses=cluster_statuses,
        cluster_meta=cluster_meta,
    )
    return jsonify({
        **result,
        "cluster_modes": cluster_modes,
    })


@app.route("/api/cluster-modes", methods=["GET", "POST"])
def api_cluster_modes():
    global cluster_modes

    if request.method == "GET":
        return jsonify({
            "cluster_modes": cluster_modes
        })

    data = request.get_json(silent=True) or {}
    incoming_modes = data.get("cluster_modes", {}) or {}

    changed = {}

    for cluster, mode in incoming_modes.items():
        if cluster not in CLUSTERS:
            continue

        mode_str = str(mode).lower().strip()
        if mode_str not in {"realtime", "simu"}:
            continue

        cluster_modes[cluster] = mode_str
        changed[cluster] = mode_str

    print("[CLUSTER MODES] updated =", changed)
    recompute_and_publish_evacuation()

    return jsonify({
        "ok": True,
        "changed": changed,
        "cluster_modes": cluster_modes,
    })


@app.route("/api/live-data", methods=["GET"])
def api_live_data():
    with sensor_lock:
        return jsonify({
            "real_clusters": sorted(list(REAL_CLUSTERS)),
            "cluster_modes": cluster_modes,
            "data": latest_sensor_data,
        })


@socketio.on("connect")
def handle_connect():
    print("[SocketIO] Web client connected")
    emit_initial_real_data()


if __name__ == "__main__":
    threading.Thread(target=mqtt_worker, daemon=True).start()
    threading.Thread(target=offline_monitor, daemon=True).start()
    socketio.run(app, host="0.0.0.0", port=5001, debug=False)