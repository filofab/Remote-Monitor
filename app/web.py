"""Pagina di configurazione: solo azioni predefinite, protette dal PIN mostrato sullo schermo.

Sicurezza:
- nessuna azione esegue comandi arbitrari: ogni endpoint chiama una funzione fissa
  con argomenti validati, e i processi partono senza shell;
- accesso solo con il PIN mostrato sullo schermo del Pi (nuovo a ogni avvio),
  con blocco dopo 5 tentativi sbagliati;
- cookie HttpOnly + SameSite=Strict e intestazione obbligatoria X-PI5 sulle richieste
  POST, cosi' un altro sito aperto sul telefono non puo' comandare il Pi;
- la pagina non legge e non mostra mai file della sessione Claude o credenziali.
"""
import hmac
import json
import re
import secrets
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from config import AUDIO_MODES, FPS_VALUES, RESOLUTIONS, moonlight_hosts

STATIC = Path(__file__).resolve().parent.parent / "web" / "index.html"
MAX_BODY = 4096


class Api:
    def __init__(self, config, state, controller, bluetooth, log):
        self.config, self.state, self.ctl, self.bt, self.log = config, state, controller, bluetooth, log
        self.tokens = set()
        self.failures = 0
        self.locked_until = 0.0
        self.lock = threading.Lock()

    # --- autenticazione -------------------------------------------------------------
    def login(self, pin):
        with self.lock:
            if time.monotonic() < self.locked_until:
                raise PermissionError("Troppi tentativi: riprova tra un minuto")
            if not hmac.compare_digest(str(pin), self.state.web_pin):
                self.failures += 1
                if self.failures >= 5:
                    self.failures = 0
                    self.locked_until = time.monotonic() + 60
                raise PermissionError("PIN errato")
            self.failures = 0
            token = secrets.token_hex(32)
            self.tokens.add(token)
            return token

    def valid(self, token):
        return bool(token) and any(hmac.compare_digest(token, t) for t in list(self.tokens))

    # --- dati ------------------------------------------------------------------------
    def status(self):
        s = self.state.snapshot()
        cfg = self.config.snapshot()
        try:
            devices = self.bt.devices() if self.bt else []
            discovering = self.bt.discovering() if self.bt else False
        except Exception:
            devices, discovering = [], False
        hosts = moonlight_hosts()
        paired = {h["uuid"].upper(): h["name"] for h in hosts if h["paired"] and h["uuid"]}
        pcs = [{"name": p["name"], "uuid": p["uuid"], "address": p["address"],
                "addresses": p["addresses"], "hevc": p["hevc"], "paired": p["uuid"] in paired,
                "current": paired.get(p["uuid"]) == cfg["host"]} for p in s["pcs"] or []]
        return {
            "state": {k: s[k] for k in ("mode", "message", "ssid", "ip", "hotspot", "pairing",
                                        "bt_code", "wifi_result", "last_error", "pc_note")},
            "settings": {k: cfg[k] for k in ("host", "resolution", "fps", "bitrate",
                                             "audio", "vsync", "frame_pacing")},
            "audio_on_pi": self.ctl.audio_on_pi,
            "hosts": hosts,
            "pcs": pcs,
            "pc_scan": s["pc_scan"],
            "bluetooth": {"devices": devices, "discovering": discovering},
            "choices": {"resolution": RESOLUTIONS, "fps": FPS_VALUES, "audio": AUDIO_MODES},
        }

    def select_pc(self, uuid, client="?"):
        """Usa un PC gia' abbinato trovato dalla ricerca (identificato dall'UUID di Moonlight)."""
        uuid = str(uuid).upper()
        host = next((h for h in moonlight_hosts()
                     if h["paired"] and h["uuid"] and h["uuid"].upper() == uuid), None)
        if not host:
            raise ValueError("PC non abbinato: premi Abbina")
        self.log(f"PC scelto da {client}: {host['name']}")
        self.ctl.choose_host(host["name"])
        self.ctl.request_restart()
        self.ctl.request_start()
        return {"ok": True}

    def settings(self, body, client="?"):
        new = {}
        if body.get("host"):           # vuoto finche' non c'e' un PC abbinato
            names = {h["name"] for h in moonlight_hosts() if h["paired"]}
            if body["host"] not in names:
                raise ValueError("PC non abbinato")
            new["host"] = body["host"]
        if "resolution" in body:
            if body["resolution"] not in RESOLUTIONS:
                raise ValueError("Risoluzione non valida")
            new["resolution"] = body["resolution"]
        if "fps" in body:
            if int(body["fps"]) not in FPS_VALUES:
                raise ValueError("FPS non validi")
            new["fps"] = int(body["fps"])
        if "bitrate" in body:
            b = int(body["bitrate"])
            if not 5000 <= b <= 150000:
                raise ValueError("Bitrate fuori intervallo (5-150 Mbps)")
            new["bitrate"] = b
        if "audio" in body:
            if body["audio"] not in AUDIO_MODES:
                raise ValueError("Modalità audio non valida")
            new["audio"] = body["audio"]
        for flag in ("vsync", "frame_pacing"):
            if flag in body:
                new[flag] = bool(body[flag])
        self.config.update(new)
        if "host" in new:
            self.ctl.choose_host(new["host"])     # diventa il PC di questa rete
        self.log(f"impostazioni aggiornate da {client}: {new}")
        if "fps" in new:
            set_display_refresh(new["fps"], self.log)
        self.ctl.request_restart()
        return {"ok": True}

    def handle(self, path, body, client="?"):
        b = body or {}
        if path == "/api/status":
            return self.status()
        if path == "/api/settings":
            return self.settings(b, client)
        if path == "/api/stream/start":
            self.ctl.request_start()
            return {"ok": True}
        if path == "/api/stream/stop":
            self.ctl.request_stop()
            return {"ok": True}
        if path == "/api/wifi/scan":
            return {"networks": self.ctl.scan_wifi()}
        if path == "/api/wifi/connect":
            self.ctl.connect_wifi(str(b.get("ssid", "")), str(b.get("password", "")))
            return {"ok": True}
        if path == "/api/pc/pair":
            return {"pin": self.ctl.pair_pc(str(b.get("address", "")).strip())}
        if path == "/api/pc/scan":
            self.ctl.discover_pcs()       # qualche secondo; risultato in /api/status
            return {"ok": True}
        if path == "/api/pc/select":
            return self.select_pc(b.get("uuid", ""), client)
        if path.startswith("/api/bt/"):
            if not self.bt:
                raise ValueError("Bluetooth non disponibile")
            action = path.rsplit("/", 1)[1]
            if action == "discover":
                self.bt.discover()
                return {"ok": True}
            fn = {"pair": self.bt.pair, "connect": self.bt.connect,
                  "disconnect": self.bt.disconnect, "remove": self.bt.remove}.get(action)
            if fn:
                fn(str(b.get("address", "")).upper())
                return {"ok": True}
        if path == "/api/system/desktop":
            self.log("passaggio al desktop GNOME richiesto dalla pagina")
            subprocess.Popen(["systemctl", "start", "--no-block", "pi5-desktop.service"])
            return {"ok": True}
        if path == "/api/system/reboot":
            self.log("riavvio richiesto dalla pagina")
            subprocess.Popen(["systemctl", "reboot"])
            return {"ok": True}
        raise LookupError("Azione sconosciuta")


def set_display_refresh(fps, log):
    """Nel kiosk (cage) porta il monitor alla frequenza piu' vicina agli fps scelti."""
    try:
        out = subprocess.run(["wlr-randr"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return                                   # fuori dal kiosk (es. dentro GNOME)
    output, best = None, None
    current_res = None
    for line in out.splitlines():
        if not line.startswith(" "):
            output = line.split()[0]
            continue
        m = re.match(r"\s+(\d+)x(\d+) px, ([\d.]+) Hz(.*)", line)
        if m and "current" in m.group(4):
            current_res = (m.group(1), m.group(2))
    for line in out.splitlines():
        m = re.match(r"\s+(\d+)x(\d+) px, ([\d.]+) Hz", line)
        if m and (m.group(1), m.group(2)) == current_res:
            hz = float(m.group(3))
            if best is None or abs(hz - fps) < abs(best - fps):
                best = hz
    if output and best and current_res:
        mode = f"{current_res[0]}x{current_res[1]}@{best:.3f}Hz"
        subprocess.run(["wlr-randr", "--output", output, "--mode", mode], timeout=10)
        log(f"monitor impostato a {mode}")


def make_server(api, port):
    class Handler(BaseHTTPRequestHandler):
        server_version = "PI5"
        sys_version = ""

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, payload, headers=None):
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _token(self):
            cookie = self.headers.get("Cookie", "")
            m = re.search(r"(?:^|;\s*)pi5=([0-9a-f]{64})", cookie)
            return m.group(1) if m else None

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                data = STATIC.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy",
                                 "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                 "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif self.path == "/api/status":
                if not api.valid(self._token()):
                    return self._send(401, {"error": "Serve il PIN"})
                self._send(200, api.status())
            else:
                self._send(404, {"error": "Non trovato"})

        def do_POST(self):
            if self.headers.get("X-PI5") != "1":
                return self._send(403, {"error": "Richiesta non valida"})
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._send(413, {"error": "Richiesta troppo grande"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._send(400, {"error": "JSON non valido"})
            if self.path == "/api/login":
                try:
                    token = api.login(body.get("pin", ""))
                except PermissionError as e:
                    return self._send(403, {"error": str(e)})
                return self._send(200, {"ok": True}, {
                    "Set-Cookie": f"pi5={token}; Path=/; HttpOnly; SameSite=Strict"})
            if not api.valid(self._token()):
                return self._send(401, {"error": "Serve il PIN"})
            try:
                self._send(200, api.handle(self.path, body, self.client_address[0]))
            except (ValueError, TypeError) as e:
                self._send(400, {"error": str(e) or "Valore non valido"})
            except LookupError as e:
                self._send(404, {"error": str(e)})
            except Exception as e:     # errore interno: messaggio breve, niente dettagli di sistema
                api.log(f"errore API {self.path}: {e!r}")
                self._send(500, {"error": "Errore interno"})

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    return server
