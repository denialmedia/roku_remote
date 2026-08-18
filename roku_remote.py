from datetime import datetime, timezone
from pathlib import Path
import json
import os
import threading
import time
from urllib.parse import quote
import xml.etree.ElementTree as ET

from flask import Flask, jsonify, render_template, request
from roku import Roku


app = Flask(__name__)

REFRESH_INTERVAL_SECONDS = int(
    os.environ.get("ROKU_DEVICE_REFRESH_SECONDS", 7 * 24 * 60 * 60)
)
DEVICE_STALE_SECONDS = int(
    os.environ.get("ROKU_DEVICE_STALE_SECONDS", 14 * 24 * 60 * 60)
)
CACHE_FILE = Path(
    os.environ.get("ROKU_DEVICE_CACHE", Path(app.instance_path) / "devices.json")
)

ECP_COMMANDS = {
    "back": "Back",
    "backspace": "Backspace",
    "down": "Down",
    "enter": "Enter",
    "fwd": "Fwd",
    "home": "Home",
    "info": "Info",
    "instantreplay": "InstantReplay",
    "left": "Left",
    "play": "Play",
    "poweroff": "PowerOff",
    "poweron": "PowerOn",
    "rev": "Rev",
    "right": "Right",
    "select": "Select",
    "up": "Up",
    "volume_down": "VolumeDown",
    "volume_mute": "VolumeMute",
    "volume_up": "VolumeUp",
}
POWER_COMMANDS = {"poweroff", "poweron"}

_cache_lock = threading.RLock()
_refresh_lock = threading.Lock()
_scheduler_lock = threading.Lock()
_scheduler_started = False
_refreshing = False


def _timestamp_to_iso(timestamp):
    if not timestamp:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def _empty_cache():
    return {"last_refresh": 0, "devices": []}


def _load_cache():
    with _cache_lock:
        try:
            data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if not isinstance(data.get("devices"), list):
                raise ValueError("Device cache has an invalid shape")
            return data
        except (FileNotFoundError, json.JSONDecodeError, OSError, ValueError):
            return _empty_cache()


def _write_cache(data):
    with _cache_lock:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        temporary_file = CACHE_FILE.with_suffix(".tmp")
        temporary_file.write_text(
            json.dumps(data, indent=2, sort_keys=True), encoding="utf-8"
        )
        temporary_file.replace(CACHE_FILE)


def _device_record(device, now=None):
    now = now or time.time()
    root = ET.fromstring(device._get("/query/device-info"))

    def value(name, default=""):
        element = root.find(name)
        return element.text if element is not None and element.text else default

    model = value("model-name", "Unknown Model")
    serial = value("serial-number")
    user_name = value("user-device-name") or value("friendly-device-name")
    is_tv = value("is-tv").lower() == "true"
    is_stick = value("is-stick").lower() == "true"
    roku_type = "TV" if is_tv else "Stick" if is_stick else "Player"

    return {
        "ip": device.host,
        "name": user_name or model or "Unknown Roku",
        "model": model,
        "serial": serial,
        "userdevicename": user_name or model or "Unknown Roku",
        "device_type": roku_type,
        "supports_power": is_tv,
        "last_seen": now,
    }


def discover_rokus():
    """Discover Roku devices and query their identifying information."""
    discovered = []
    for device in Roku.discover(timeout=10):
        try:
            discovered.append(_device_record(device))
        except Exception as exc:
            app.logger.warning("Could not query discovered Roku %s: %s", device.host, exc)
    return discovered


def _device_key(device):
    return ("serial", device["serial"]) if device.get("serial") else ("ip", device["ip"])


def _merge_devices(cached_devices, discovered_devices, now=None):
    """Update discovered devices while retaining temporarily unavailable ones."""
    now = now or time.time()
    discovered_by_key = {_device_key(device): device for device in discovered_devices}
    merged = []
    matched_keys = set()

    for cached in cached_devices:
        key = _device_key(cached)
        replacement = discovered_by_key.get(key)

        # A device without a serial may later report one; match it by IP too.
        if replacement is None:
            replacement = next(
                (device for device in discovered_devices if device["ip"] == cached["ip"]),
                None,
            )

        if replacement is not None:
            merged.append(replacement)
            matched_keys.add(_device_key(replacement))
        elif now - cached.get("last_seen", 0) < DEVICE_STALE_SECONDS:
            merged.append(cached)

    for device in discovered_devices:
        if _device_key(device) not in matched_keys:
            merged.append(device)

    return sorted(merged, key=lambda device: (device["name"].lower(), device["ip"]))


def refresh_device_cache():
    """Refresh the persistent device cache. A concurrent caller gets current data."""
    global _refreshing

    if not _refresh_lock.acquire(blocking=False):
        return _load_cache()

    _refreshing = True
    try:
        discovered = discover_rokus()
        now = time.time()
        with _cache_lock:
            current = _load_cache()
            updated = {
                "last_refresh": now,
                "devices": _merge_devices(current["devices"], discovered, now),
            }
            _write_cache(updated)
        return updated
    finally:
        _refreshing = False
        _refresh_lock.release()


def _cache_is_due(cache):
    return time.time() - cache.get("last_refresh", 0) >= REFRESH_INTERVAL_SECONDS


def _background_refresh():
    try:
        refresh_device_cache()
    except Exception:
        app.logger.exception("Background Roku discovery failed")


def ensure_background_refresh():
    cache = _load_cache()
    if _cache_is_due(cache) and not _refreshing and not _refresh_lock.locked():
        threading.Thread(
            target=_background_refresh, name="roku-device-refresh", daemon=True
        ).start()


def _refresh_scheduler():
    # Requests also check the cache age. This loop handles a continuously running app.
    while True:
        time.sleep(min(6 * 60 * 60, max(60, REFRESH_INTERVAL_SECONDS)))
        ensure_background_refresh()


@app.before_request
def _start_refresh_scheduler():
    global _scheduler_started
    if _scheduler_started:
        return
    with _scheduler_lock:
        if not _scheduler_started:
            threading.Thread(
                target=_refresh_scheduler, name="roku-refresh-scheduler", daemon=True
            ).start()
            _scheduler_started = True


def _public_cache(cache):
    devices = []
    now = time.time()
    for cached in cache["devices"]:
        device = dict(cached)
        device["last_seen_at"] = _timestamp_to_iso(device.pop("last_seen", 0))
        device["stale"] = now - cached.get("last_seen", 0) >= REFRESH_INTERVAL_SECONDS
        devices.append(device)

    return {
        "devices": devices,
        "last_updated_at": _timestamp_to_iso(cache.get("last_refresh", 0)),
        "refreshing": _refreshing,
        "refresh_due": _cache_is_due(cache),
    }


def _cached_device(ip):
    return next((device for device in _load_cache()["devices"] if device["ip"] == ip), None)


def _open_native_search(ip):
    """Ask Roku's system UI to open its Search location directly."""
    Roku(ip)._post("/launch/562859?ui-location=search")


def _control_error_message(exc):
    message = str(exc).strip()
    if not message or message in {"b''", 'b""'}:
        return (
            "Roku rejected remote control. On the Roku, set Settings > System > "
            "Advanced system settings > Control by mobile apps > Network access to Enabled."
        )
    return message


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/devices")
def devices():
    cache = _load_cache()
    if not cache["devices"]:
        try:
            cache = refresh_device_cache()
        except Exception:
            app.logger.exception("Initial Roku discovery failed")
    elif _cache_is_due(cache):
        ensure_background_refresh()
    return jsonify(_public_cache(cache))


@app.route("/devices/refresh", methods=["POST"])
def refresh_devices():
    try:
        return jsonify(_public_cache(refresh_device_cache()))
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 502


@app.route("/discover")
def discover():
    """Backward-compatible endpoint for older clients."""
    try:
        return jsonify(refresh_device_cache()["devices"])
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 502


@app.route("/remote/<ip>")
def remote(ip):
    return render_template("remote.html", ip=ip)


@app.route("/search/open", methods=["POST"])
def open_search():
    data = request.get_json(silent=True) or {}
    ip = data.get("ip")
    if not ip:
        return jsonify({"status": "error", "message": "A Roku device is required"}), 400

    try:
        _open_native_search(ip)
        return jsonify({"status": "success"})
    except Exception as exc:
        return jsonify(
            {"status": "error", "message": _control_error_message(exc)}
        ), 502


@app.route("/launch/<ip>/<app_id>", methods=["POST"])
def launch_app(ip, app_id):
    try:
        roku = Roku(ip)
        roku[app_id].launch()
        return jsonify({"status": "success"})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 502


@app.route("/apps/<ip>")
def get_apps(ip):
    try:
        roku = Roku(ip)
        apps = [
            {
                "id": installed_app.id,
                "name": installed_app.name,
                "icon_url": f"http://{ip}:8060/query/icon/{installed_app.id}",
            }
            for installed_app in roku.apps
        ]
        return jsonify(apps)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 502


@app.route("/command", methods=["POST"])
def send_command():
    data = request.get_json(silent=True) or {}
    ip = data.get("ip")
    command = data.get("command")

    if not ip or command not in ECP_COMMANDS:
        return jsonify({"status": "error", "message": "Invalid command"}), 400

    if command in POWER_COMMANDS:
        device = _cached_device(ip)
        if not device or not device.get("supports_power"):
            return jsonify(
                {"status": "error", "message": "Power control is only available for Roku TVs"}
            ), 400

    try:
        Roku(ip)._post(f"/keypress/{ECP_COMMANDS[command]}")
        return jsonify({"status": "success"})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 502


@app.route("/keypress", methods=["POST"])
def send_keypress():
    data = request.get_json(silent=True) or {}
    ip = data.get("ip")
    text = data.get("text")

    if not ip or not isinstance(text, str) or not text or len(text) > 256:
        return jsonify({"status": "error", "message": "Text must contain 1 to 256 characters"}), 400

    try:
        roku = Roku(ip)
        for character in text:
            roku._post(f"/keypress/Lit_{quote(character, safe='')}")
        return jsonify({"status": "success"})
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 502


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=6969)
