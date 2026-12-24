"""Configurazione persistente e stato condiviso del kiosk PI5."""
import json
import os
import secrets
import string
import threading
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "pi5-kiosk"
CONFIG_FILE = CONFIG_DIR / "config.json"
MOONLIGHT_CONF = (Path.home() / ".var/app/com.moonlight_stream.Moonlight/config"
                  / "Moonlight Game Streaming Project" / "Moonlight.conf")
APP_NAME = "Virtual Display"

RESOLUTIONS = ["1280x720", "1600x900", "1920x1080", "2560x1440", "3840x2160"]
FPS_VALUES = [30, 60, 90, 120, 144]
AUDIO_MODES = ["auto", "pc", "pi"]   # auto: sul Pi se c'e' un'uscita Bluetooth


def _random_password(n=12):
    alphabet = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


DEFAULTS = {
    "host": "",                  # nome del PC come lo salva Moonlight; vuoto = primo abbinato
    "network_hosts": {},         # rete (SSID o sottorete) -> PC usato l'ultima volta su quella rete
    "resolution": "1920x1080",
    "fps": 120,
    "bitrate": 40000,            # Kbps
    "audio": "auto",
    "vsync": False,
    "frame_pacing": False,
    "hotspot_ssid": "PI5-Setup",
    "hotspot_password": None,    # generata al primo avvio
    "web_port": 8080,
}


class Config:
    def __init__(self):
        self._lock = threading.Lock()
        self.data = dict(DEFAULTS)
        if CONFIG_FILE.exists():
            try:
                self.data.update(json.loads(CONFIG_FILE.read_text()))
            except (OSError, ValueError):
                pass
        if not self.data.get("hotspot_password"):
            self.data["hotspot_password"] = _random_password()
            self.save()

    def __getitem__(self, key):
        with self._lock:
            return self.data[key]

    def update(self, values):
        with self._lock:
            self.data.update(values)
        self.save()

    def snapshot(self):
        with self._lock:
            return dict(self.data)

    def save(self):
        with self._lock:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            tmp = CONFIG_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2))
            os.chmod(tmp, 0o600)
            tmp.replace(CONFIG_FILE)


class State:
    """Stato in memoria letto dallo schermo e dalla pagina web."""

    def __init__(self):
        self._lock = threading.Lock()
        self.web_pin = f"{secrets.randbelow(10**6):06d}"   # nuovo a ogni avvio
        self.values = {
            # starting | waiting_pc | streaming | stopped | no_hevc | hotspot | connecting_wifi
            "mode": "starting",
            "message": "Avvio in corso...",
            "ssid": None,
            "ip": None,
            "hotspot": False,
            "host_address": None,
            "pairing": None,         # {"address", "pin", "status"}
            "bt_code": None,         # codice da digitare su una tastiera Bluetooth
            "wifi_result": None,
            "last_error": None,
            "pcs": [],               # PC con Apollo trovati dall'ultima ricerca nella rete
            "pc_scan": None,         # {"running", "time", "networks", "skipped"}
            "pc_note": None,         # es. passaggio automatico a un altro PC abbinato
            "pc_hint": None,         # riga per lo schermo quando il PC non risponde
        }

    def set(self, **kw):
        with self._lock:
            self.values.update(kw)

    def get(self, key):
        with self._lock:
            return self.values.get(key)

    def snapshot(self):
        with self._lock:
            return dict(self.values)


def moonlight_hosts():
    """Legge i PC abbinati dal file di Moonlight (formato QSettings)."""
    hosts = {}
    try:
        lines = MOONLIGHT_CONF.read_text(errors="replace").splitlines()
    except OSError:
        return []
    section = None
    for line in lines:
        if line.startswith("["):
            section = line.strip("[]")
            continue
        if section != "hosts" or "=" not in line:
            continue
        key, value = line.split("=", 1)
        parts = key.split("\\")
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        hosts.setdefault(parts[0], {})[parts[1]] = value
    result = []
    for h in hosts.values():
        if "hostname" not in h:
            continue
        addrs = [h.get(k) for k in ("manualaddress", "localaddress") if h.get(k)]
        result.append({
            "name": h["hostname"],
            "uuid": h.get("uuid", ""),
            "addresses": list(dict.fromkeys(a.split(":")[0] for a in addrs)),
            "paired": bool(h.get("srvcert")),
        })
    return result
