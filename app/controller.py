"""Ciclo principale: rete, hotspot di configurazione e stream Moonlight."""
import os
import re
import secrets
import signal
import socket
import subprocess
import threading
import time
import urllib.request

import network
from bt import bluetooth_audio_active
from config import APP_NAME, moonlight_hosts

MOONLIGHT = ["flatpak", "run", "com.moonlight_stream.Moonlight"]
NETWORK_WAIT = 30          # secondi prima di accendere l'hotspot
HOTSPOT_RETRY = 180        # senza client collegati, ogni tanto riprova le reti note
UNREACHABLE_KILL = 15      # PC sparito durante lo stream: chiude Moonlight dopo questi secondi
IMPORTANT_RE = re.compile(r"Video stream is|Renderer '|software decoding|Connection terminated|"
                          r"Launch response|Quit event|Detected quit|Unable to find working decoder")
QUIT_RE = re.compile(r"Detected quit(AndExit)? (key|gamepad button) combo|Quit event received")


def serverinfo(address, timeout=2.0):
    try:
        with urllib.request.urlopen(f"http://{address}:47989/serverinfo", timeout=timeout) as r:
            return r.read(4096).decode(errors="replace")
    except (OSError, ValueError):
        return None


def pc_offers_hevc(address):
    """False se Apollo dichiara di non avere un encoder HEVC (il Pi decodifica solo HEVC).

    Succede quando l'encoder della GPU non e' partito e Apollo ripiega su quello software:
    Moonlight allora negozia H.264, non trova un decoder hardware e mostra un errore.
    None se non si riesce a saperlo.
    """
    info = serverinfo(address, timeout=3)
    m = re.search(r"<ServerCodecModeSupport>(\d+)<", info or "")
    if not m:
        return None
    return bool(int(m.group(1)) & 0x100)      # SCM_HEVC


def resolve_mdns(name):
    try:
        return socket.gethostbyname(f"{name}.local")
    except OSError:
        return None


LOG_DIR = os.path.expanduser("~/.cache/pi5-kiosk")


def _signal_group(p, sig):
    """Manda sig a tutto il gruppo di processi di Moonlight (flatpak, bwrap, moonlight)."""
    try:
        os.killpg(p.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _group_alive(p):
    try:
        os.killpg(p.pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class Controller:
    def __init__(self, config, state, log):
        self.config = config
        self.state = state
        self.log = log
        self.proc = None
        self.wake = threading.Event()
        self.manual_stop = False       # l'utente ha chiuso lo stream: niente riconnessione automatica
        self.restart_requested = False
        self.audio_on_pi = None
        self.lock = threading.Lock()
        self.dry_run = False           # --no-stream: per le prove, non avvia mai Moonlight
        self.killed_by_us = False

    # --- comandi da schermo e pagina ---------------------------------------------
    def request_start(self):
        self.manual_stop = False
        self.wake.set()

    def request_stop(self):
        self.manual_stop = True
        self._kill_stream()

    def request_restart(self):
        """Riavvia lo stream per applicare impostazioni nuove."""
        if self.proc and self.proc.poll() is None:
            self.restart_requested = True
            self._kill_stream()
        self.wake.set()

    # --- PC ------------------------------------------------------------------------
    def find_host(self):
        """Indirizzo raggiungibile del PC scelto: prima mDNS, poi gli indirizzi salvati."""
        name = self.config["host"]
        if not name:                   # prima installazione: il primo PC abbinato in Moonlight
            paired = [h["name"] for h in moonlight_hosts() if h["paired"]]
            if not paired:
                return None
            name = paired[0]
            self.config.update({"host": name})
        candidates = []
        ip = resolve_mdns(name)
        if ip:
            candidates.append(ip)
        for h in moonlight_hosts():
            if h["name"] == name and h["paired"]:
                candidates += h["addresses"]
        for addr in dict.fromkeys(candidates):
            if serverinfo(addr):
                return addr
        return None

    def pair_pc(self, address):
        """Abbina un PC nuovo: il PIN va inserito nella scheda 'PIN Pairing' di Apollo."""
        if not re.fullmatch(r"[A-Za-z0-9.\-]{1,253}", address or ""):
            raise ValueError("Indirizzo del PC non valido")
        info = serverinfo(address, timeout=3)
        if not info:
            raise ValueError(f"Nessun Apollo/Sunshine risponde su {address}")
        hostname = re.search(r"<hostname>([^<]*)", info)
        pin = f"{secrets.randbelow(9000) + 1000}"
        self.state.set(pairing={"address": address, "pin": pin, "status": "waiting",
                                "hostname": hostname.group(1) if hostname else address})
        self.request_stop()

        def work():
            try:
                r = subprocess.run([*MOONLIGHT, "pair", address, "--pin", pin],
                                   capture_output=True, text=True, timeout=300)
                ok = r.returncode == 0
            except subprocess.TimeoutExpired:
                ok = False
            paired = any(h["paired"] and address in h["addresses"] for h in moonlight_hosts())
            p = self.state.get("pairing") or {}
            p["status"] = "ok" if (ok or paired) else "failed"
            self.state.set(pairing=p)
            if p["status"] == "ok" and p.get("hostname"):
                self.config.update({"host": p["hostname"]})
                self.request_start()
        threading.Thread(target=work, daemon=True).start()
        return pin

    # --- rete ----------------------------------------------------------------------
    def wait_network(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if network.connectivity() in ("full", "limited"):
                return True
            time.sleep(2)
        return False

    def start_hotspot(self):
        cfg = self.config.snapshot()
        self.state.set(mode="hotspot", message="Nessuna rete Wi-Fi: hotspot di configurazione attivo")
        self.log(f"accendo l'hotspot {cfg['hotspot_ssid']}")
        self._cached_scan = network.scan()     # in modalita' hotspot la scansione e' limitata
        if network.hotspot_up(cfg["hotspot_ssid"], cfg["hotspot_password"]):
            self.state.set(hotspot=True, ssid=cfg["hotspot_ssid"], ip=network.lan_ip())
        else:
            self.state.set(last_error="Impossibile accendere l'hotspot")

    def scan_wifi(self):
        if self.state.get("hotspot"):
            return getattr(self, "_cached_scan", [])
        return network.scan()

    def connect_wifi(self, ssid, password):
        if not ssid or len(ssid.encode()) > 32:
            raise ValueError("Nome della rete non valido")
        if password and not 8 <= len(password) <= 63:
            raise ValueError("La password Wi-Fi deve avere da 8 a 63 caratteri")

        def work():
            was_hotspot = self.state.get("hotspot")
            self.state.set(mode="connecting_wifi", message=f"Collegamento a {ssid}...", wifi_result=None)
            if was_hotspot:
                network.hotspot_down()
                self.state.set(hotspot=False)
            ok, msg = network.connect(ssid, password)
            self.state.set(wifi_result={"ssid": ssid, "ok": ok, "message": msg})
            if not ok and was_hotspot:
                self.start_hotspot()
            self.wake.set()
        threading.Thread(target=work, daemon=True).start()

    # --- stream ----------------------------------------------------------------------
    def _audio_args(self):
        mode = self.config["audio"]
        on_pi = mode == "pi" or (mode == "auto" and bluetooth_audio_active())
        self.audio_on_pi = on_pi
        return ["--no-audio-on-host"] if on_pi else ["--audio-on-host"]

    def stream_command(self, address):
        c = self.config.snapshot()
        return [*MOONLIGHT, "stream", address, APP_NAME,
                "--resolution", c["resolution"], "--fps", str(c["fps"]),
                # borderless: in cage "fullscreen" fa fallire EGL e Moonlight ripiega sul software
                "--bitrate", str(c["bitrate"]), "--display-mode", "borderless",
                "--video-codec", "HEVC", "--video-decoder", "hardware",
                "--no-hdr", "--no-yuv444", *self._audio_args(),
                "--absolute-mouse", "--no-game-optimization", "--quit-after",
                "--vsync" if c["vsync"] else "--no-vsync",
                "--frame-pacing" if c["frame_pacing"] else "--no-frame-pacing",
                "--keep-awake", "--capture-system-keys", "always"]

    def _kill_stream(self):
        with self.lock:
            p = self.proc
        if p and p.poll() is None:
            self.killed_by_us = True      # SIGTERM arriva a Moonlight come "Quit event received"
            # Il SIGTERM va a tutto il gruppo: mandato solo a "flatpak run" lasciava vivi
            # bwrap e moonlight, orfani, e il Moonlight successivo trovava decoder e schermo occupati.
            _signal_group(p, signal.SIGTERM)
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                pass
        if p:
            for _ in range(10):           # aspetta che escano anche bwrap e moonlight
                if not _group_alive(p):
                    return
                time.sleep(0.5)
            _signal_group(p, signal.SIGKILL)

    def run_stream(self, address):
        cmd = self.stream_command(address)
        self.log("avvio stream: " + " ".join(cmd[3:]))
        self.state.set(mode="streaming", message=f"Schermo esteso di {self.config['host']} attivo",
                       host_address=address)
        started = time.monotonic()
        log_tail = []
        self.killed_by_us = False
        with self.lock:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, errors="replace", start_new_session=True)
        p = self.proc

        flags = {"quit": False, "terminated": False}

        # output completo dell'ultimo stream (e del precedente) per la diagnosi
        os.makedirs(LOG_DIR, exist_ok=True)
        log_path = os.path.join(LOG_DIR, "moonlight.log")
        if os.path.exists(log_path):
            os.replace(log_path, log_path + ".1")
        log_file = open(log_path, "w", encoding="utf-8")
        log_file.write(" ".join(cmd) + "\n")

        def reader():
            in_stats = False
            for line in p.stdout:
                log_file.write(line)
                log_file.flush()
                # le righe utili finiscono nel log del kiosk (journalctl -b _COMM=python3)
                if line.startswith("Global video stats"):
                    in_stats = True
                if in_stats or IMPORTANT_RE.search(line):
                    self.log("moonlight: " + line.rstrip()[:200])
                if in_stats and not line.strip():
                    in_stats = False
                if QUIT_RE.search(line):
                    flags["quit"] = True
                elif "Connection terminated" in line:
                    flags["terminated"] = True    # Moonlight resta su una finestra di errore
                log_tail.append(line.rstrip())
                del log_tail[:-40]
            log_file.close()
        threading.Thread(target=reader, daemon=True).start()

        unreachable_since = None
        audio_bt = self.audio_on_pi
        while p.poll() is None:
            time.sleep(3)
            if flags["terminated"] and not flags["quit"]:
                self.log("connessione persa: chiudo Moonlight e riprovo")
                self._kill_stream()
                break
            if serverinfo(address) is None:
                unreachable_since = unreachable_since or time.monotonic()
                if time.monotonic() - unreachable_since > UNREACHABLE_KILL:
                    self.log("PC non raggiungibile: chiudo lo stream")
                    self._kill_stream()
            else:
                unreachable_since = None
            if self.config["audio"] == "auto" and bluetooth_audio_active() != audio_bt:
                self.log("cambiata l'uscita audio Bluetooth: riavvio lo stream")
                self.restart_requested = True
                self._kill_stream()

        self._kill_stream()               # nessun processo di Moonlight deve sopravvivere
        self.log(f"stream terminato (codice {p.returncode}, {time.monotonic() - started:.0f} s)")
        if p.returncode and not self.killed_by_us:
            # uscita con errore: le ultime righe di Moonlight spiegano il perche'
            for line in log_tail[-15:]:
                if line.strip() and "WoL packet" not in line:
                    self.log("moonlight> " + line[:200])
        if self.restart_requested:
            self.restart_requested = False
            return
        if flags["quit"] and not self.killed_by_us:
            self.manual_stop = True       # chiuso dall'utente (Ctrl+Alt+Shift+Q o finestra chiusa)
            return
        errors = [l for l in log_tail if "Connection terminated" in l or "SDL Error" in l]
        if errors:
            self.state.set(last_error=errors[-1][-200:])
        if time.monotonic() - started < 10:
            time.sleep(5)                 # evita di martellare il PC se lo stream cade subito

    # --- ciclo principale --------------------------------------------------------------
    def run(self):
        self.state.set(mode="starting", message="Ricerca della rete Wi-Fi...")
        if not self.wait_network(NETWORK_WAIT):
            self.start_hotspot()
        hotspot_since = time.monotonic()
        last_host_seen = None

        while True:
            ssid, _ = network.wifi_info()
            self.state.set(ssid=ssid, ip=network.lan_ip())

            if self.state.get("hotspot"):
                if network.hotspot_clients() == 0 and time.monotonic() - hotspot_since > HOTSPOT_RETRY:
                    self.log("hotspot senza client: riprovo le reti salvate")
                    network.hotspot_down()
                    self.state.set(hotspot=False)
                    network.autoconnect_known()
                    if not self.wait_network(NETWORK_WAIT):
                        self.start_hotspot()
                    hotspot_since = time.monotonic()
                self.wake.wait(5)
                self.wake.clear()
                continue

            if self.state.get("mode") == "connecting_wifi":
                self.wake.wait(2)
                self.wake.clear()
                continue

            address = self.find_host()
            if address and last_host_seen is False:
                self.manual_stop = False      # il PC e' tornato (riacceso): riparte da solo
            last_host_seen = bool(address)

            pairing = self.state.get("pairing")
            if pairing and pairing.get("status") == "waiting":
                self.state.set(mode="waiting_pc", message="Abbinamento in corso...")
            elif address and not self.manual_stop and not self.dry_run:
                if pc_offers_hevc(address) is False:
                    if self.state.get("mode") != "no_hevc":
                        self.log("il PC non offre HEVC (encoder della GPU non attivo in Apollo): "
                                 "non avvio Moonlight")
                    self.state.set(mode="no_hevc", message=(
                        f"{self.config['host']} non offre HEVC: l'encoder della GPU in Apollo non è "
                        "attivo. Sul PC riavvia il servizio ApolloService."))
                    self.wake.wait(15)
                    self.wake.clear()
                    continue
                self.run_stream(address)
                continue
            elif address:
                self.state.set(mode="stopped", message=f"{self.config['host']} è pronto: premi Riconnetti")
            else:
                target = self.config["host"] or "un PC abbinato (abbinalo dalla pagina)"
                self.state.set(mode="waiting_pc", message=f"In attesa di {target}...")
            self.wake.wait(5)
            self.wake.clear()
