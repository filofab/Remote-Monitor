"""Ciclo principale: rete, hotspot di configurazione, ricerca del PC e stream Moonlight."""
import os
import re
import secrets
import signal
import socket
import subprocess
import threading
import time

import discovery
import network
from bt import bluetooth_audio_active
from config import APP_NAME, moonlight_hosts
from discovery import parse_serverinfo, serverinfo

MOONLIGHT = ["flatpak", "run", "com.moonlight_stream.Moonlight"]
NETWORK_WAIT = 30          # secondi prima di accendere l'hotspot
HOTSPOT_RETRY = 180        # senza client collegati, ogni tanto riprova le reti note
UNREACHABLE_KILL = 15      # PC sparito durante lo stream: chiude Moonlight dopo questi secondi
SCAN_INTERVAL = 45         # PC che non risponde: lo cerca in tutta la rete al massimo ogni 45 s...
SCAN_INTERVAL_IDLE = 180   # ...e ogni 3 minuti se manca da piu' di SCAN_IDLE_AFTER (es. spento)
SCAN_IDLE_AFTER = 600
MAX_NETWORKS = 20          # reti ricordate, ognuna con il suo PC
IMPORTANT_RE = re.compile(r"Video stream is|Renderer '|software decoding|Connection terminated|"
                          r"Launch response|Quit event|Detected quit|Unable to find working decoder")
QUIT_RE = re.compile(r"Detected quit(AndExit)? (key|gamepad button) combo|Quit event received")


def pc_offers_hevc(address):
    """False se Apollo dichiara di non avere un encoder HEVC (il Pi decodifica solo HEVC).

    Succede quando l'encoder della GPU non e' partito e Apollo ripiega su quello software:
    Moonlight allora negozia H.264, non trova un decoder hardware e mostra un errore.
    None se non si riesce a saperlo.
    """
    info = parse_serverinfo(serverinfo(address, timeout=3))
    return info["hevc"] if info else None


def resolve_mdns(name):
    try:
        return socket.gethostbyname(f"{name}.local")
    except (OSError, UnicodeError):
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
        self.wifi_busy = False         # collegamento a un Wi-Fi chiesto dalla pagina in corso
        self.scan_lock = threading.Lock()
        self.last_scan = 0.0           # time.monotonic() dell'ultima ricerca dei PC nella rete
        self.last_scan_full = False    # l'ultima ricerca ha provato anche tutti gli indirizzi
        self.last_scan_summary = None
        self.missing_since = None      # da quando il PC da usare non risponde (su questa rete)
        self.net = None                # (ssid, ip): se cambia, i PC trovati prima non valgono piu'
        self.net_key = None            # nome della rete per ricordarne il PC (SSID o sottorete)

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
        """Indirizzo del PC da usare, oppure None (con un suggerimento per lo schermo in pc_hint).

        Il PC e' quello usato l'ultima volta su questa rete, altrimenti quello scelto. Lo cerca per
        nome (mDNS), agli indirizzi dell'ultima ricerca nella rete e a quelli salvati da Moonlight,
        controllando che risponda proprio lui (stesso UUID). Se non risponde, lo cerca nella rete
        (al massimo ogni SCAN_INTERVAL secondi), cosi' lo ritrova anche con un IP nuovo: su una rete
        dove ha gia' usato un PC prova tutti gli indirizzi, su una rete nuova chiede solo ai PC che
        si annunciano (mDNS), perche' in un hotel o in ufficio una scansione sembrerebbe sospetta;
        la prova di tutti gli indirizzi li' parte solo dal pulsante della pagina.
        Su una rete dove non ha mai usato nessun PC, se quello scelto non c'e', passa a un altro
        PC gia' abbinato che risponde. Su una rete che ha gia' il suo PC lo aspetta: un PC diverso
        si sceglie dalla pagina (cosi' un riavvio del PC di casa non sposta lo schermo su un altro).
        """
        paired = [h for h in moonlight_hosts() if h["paired"]]
        if not paired:                 # prima installazione: indica sullo schermo i PC da abbinare
            self._auto_discover("Cerco i PC con Apollo nella rete...")
            self._set_hint(None, paired)
            return None
        by_name = {h["name"]: h for h in paired}
        remembered = self.config["network_hosts"].get(self.net_key) if self.net_key else None
        if remembered not in by_name:
            remembered = None
        name = remembered or (self.config["host"] if self.config["host"] in by_name
                              else paired[0]["name"])
        if name != self.config["host"]:
            self.log(f"PC da usare su {self.net_key}: {name}")
            self.config.update({"host": name})
        host = by_name[name]
        address = self._reach(host)
        if not address and self._auto_discover(f"Cerco {name} nella rete..."):
            address = self._reach(host)
        if not address and not remembered:
            address = self._switch_to_other(host, paired)
        if address:
            self.missing_since = None
            self.state.set(pc_hint=None)
            return address
        self._set_hint(host, paired)
        return None

    def _reach(self, host):
        """Primo indirizzo a cui risponde proprio quel PC (stesso UUID di Moonlight), o None."""
        uuid = host["uuid"].upper()
        found = [a for pc in self.state.get("pcs") or [] if pc["uuid"] == uuid
                 for a in pc["addresses"]]
        candidates = [resolve_mdns(host["name"]), *found, *host["addresses"]]
        for addr in dict.fromkeys(a for a in candidates if a):
            info = parse_serverinfo(serverinfo(addr))
            if info and (not uuid or not info["uuid"] or info["uuid"] == uuid):
                return addr
        return None

    def _switch_to_other(self, host, paired):
        """Rete senza un PC ricordato: usa un altro PC gia' abbinato trovato dalla ricerca."""
        present = {pc["uuid"] for pc in self.state.get("pcs") or []}
        for other in paired:
            if other is host or other["uuid"].upper() not in present:
                continue
            address = self._reach(other)
            if address:
                self.log(f"{host['name']} non risponde su {self.net_key}: "
                         f"uso {other['name']}, già abbinato")
                self.state.set(pc_note=f"{host['name']} non è in questa rete: "
                                       f"uso {other['name']}, già abbinato.")
                self.config.update({"host": other["name"]})
                return address
        return None

    def _set_hint(self, host, paired):
        """Riga per lo schermo quando il PC non risponde: cosa c'e' in rete e cosa fare."""
        pcs = self.state.get("pcs") or []
        known = {h["uuid"].upper() for h in paired}
        new = [p for p in pcs if p["uuid"] not in known]
        others = [p for p in pcs if p["uuid"] in known
                  and not (host and p["uuid"] == host["uuid"].upper())]
        if new:
            hint = ("In rete: " + ", ".join(f"{p['name']} ({p['address']})" for p in new[:3])
                    + ". Abbinalo dalla pagina di configurazione.")
        elif len(others) == 1:
            hint = (f"In rete c'è {others[0]['name']}, già abbinato: "
                    "sceglilo dalla pagina di configurazione.")
        elif others:
            hint = (f"In rete ci sono {', '.join(p['name'] for p in others[:3])}, già abbinati: "
                    "scegline uno dalla pagina di configurazione.")
        elif (scan := self.state.get("pc_scan")) and scan.get("full"):
            hint = f"Nessun PC con Apollo trovato in {', '.join(scan['networks']) or 'questa rete'}."
        elif scan:
            hint = ("Nessun PC con Apollo si annuncia in questa rete: nella pagina di "
                    "configurazione premi Cerca PC in rete per provare tutti gli indirizzi.")
        else:
            hint = None
        self.state.set(pc_hint=hint)

    def _auto_discover(self, message):
        """Ricerca nella rete quando il PC non risponde, non troppo spesso; True se ha cercato."""
        now = time.monotonic()
        self.missing_since = self.missing_since or now
        interval = SCAN_INTERVAL if now - self.missing_since < SCAN_IDLE_AFTER else SCAN_INTERVAL_IDLE
        if self.scan_lock.locked() or now - self.last_scan < interval:
            return False
        self.state.set(message=message)
        # tutti gli indirizzi solo dove si e' gia' usato un PC; sulle reti nuove solo mDNS
        self.discover_pcs(full=self.net_key in self.config["network_hosts"])
        return True

    def discover_pcs(self, full=True):
        """Cerca i PC con Apollo (mDNS e, con full, porta 47989 di ogni indirizzo); aggiorna lo stato.

        full=True e' il pulsante della pagina: prova sempre tutti gli indirizzi."""
        with self.scan_lock:           # una ricerca alla volta: chi arriva dopo usa il risultato
            if time.monotonic() - self.last_scan < 3 and (self.last_scan_full or not full):
                return
            self.state.set(pc_scan=dict(self.state.get("pc_scan") or {"networks": [], "skipped": []},
                                        running=True))
            try:
                r = discovery.discover(full=full)
            except Exception as e:     # la ricerca non deve mai fermare il kiosk
                self.log(f"ricerca dei PC non riuscita: {e!r}")
                r = {"pcs": [], "networks": [], "skipped": []}
            self.last_scan = time.monotonic()
            self.last_scan_full = full
            self.state.set(pcs=r["pcs"], pc_scan={"running": False, "time": time.time(),
                                                  "networks": r["networks"],
                                                  "skipped": r["skipped"], "full": full})
            summary = ", ".join(f"{p['name']} {p['address']}" for p in r["pcs"]) or "nessun PC"
            if summary != self.last_scan_summary:
                self.last_scan_summary = summary
                where = f"in {', '.join(r['networks']) or 'nessuna rete'}" if full else "(solo mDNS)"
                self.log(f"ricerca dei PC {where}: {summary}")

    def choose_host(self, name):
        """PC scelto dalla pagina (o appena abbinato): da ora e' quello di questa rete."""
        self.config.update({"host": name})
        self._remember_host(name)
        self.state.set(pc_note=None)

    def _remember_host(self, name):
        """Ricorda quale PC si usa su questa rete (le ultime MAX_NETWORKS reti)."""
        if not self.net_key or not name or self.state.get("hotspot"):
            return
        hosts = dict(self.config["network_hosts"])
        if hosts.get(self.net_key) == name:
            return
        hosts.pop(self.net_key, None)
        hosts[self.net_key] = name
        while len(hosts) > MAX_NETWORKS:
            hosts.pop(next(iter(hosts)))
        self.config.update({"network_hosts": hosts})

    def pair_pc(self, address):
        """Abbina un PC nuovo: il PIN va inserito nella scheda 'PIN Pairing' di Apollo."""
        if not re.fullmatch(r"[A-Za-z0-9.\-]{1,253}", address or ""):
            raise ValueError("Indirizzo del PC non valido")
        info = parse_serverinfo(serverinfo(address, timeout=3))
        if not info:
            raise ValueError(f"Nessun Apollo/Sunshine risponde su {address}")
        pin = f"{secrets.randbelow(9000) + 1000}"
        self.state.set(pairing={"address": address, "pin": pin, "status": "waiting",
                                "hostname": info["name"]})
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
                self.choose_host(p["hostname"])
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
        if self.wifi_busy:
            raise ValueError("Un collegamento Wi-Fi è già in corso")
        self.wifi_busy = True          # il ciclo principale si ferma finche' non ha finito

        def work():
            was_hotspot = self.state.get("hotspot")
            self.state.set(mode="connecting_wifi", message=f"Collegamento a {ssid}...", wifi_result=None)
            try:
                if was_hotspot:
                    network.hotspot_down()
                    self.state.set(hotspot=False)
                ok, msg = network.connect(ssid, password)
                self.state.set(wifi_result={"ssid": ssid, "ok": ok, "message": msg})
                if not ok and was_hotspot:
                    self.start_hotspot()
                else:
                    # Prima la modalita' restava "connecting_wifi" e il ciclo principale non
                    # cercava piu' il PC: il kiosk restava fermo su "Collegamento a ..." per sempre.
                    self.state.set(mode="starting", message=(
                        f"Collegato a {ssid}: ricerca del PC..." if ok
                        else f"Collegamento a {ssid} non riuscito"))
            finally:
                self.wifi_busy = False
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
        self._remember_host(self.config["host"])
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
    def _update_network(self):
        """Aggiorna SSID e IP; su una rete nuova dimentica i PC trovati e li cerca subito."""
        ssid, _ = network.wifi_info()
        nets = discovery.local_networks()
        ip = nets[0][1] if nets else None
        self.state.set(ssid=ssid, ip=ip)
        if (ssid, ip) != self.net:
            self.net = (ssid, ip)
            self.net_key = ssid or (str(nets[0][2]) if nets else None)
            self.last_scan = 0.0
            self.last_scan_full = False
            self.last_scan_summary = None
            self.missing_since = None
            self.state.set(pcs=[], pc_scan=None, pc_note=None, pc_hint=None)
            if ip:
                self.log(f"rete: {self.net_key}, IP {ip}")

    def run(self):
        self.state.set(mode="starting", message="Ricerca della rete Wi-Fi...")
        if not self.wait_network(NETWORK_WAIT):
            self.start_hotspot()
        hotspot_since = time.monotonic()
        last_host_seen = None

        while True:
            self._update_network()

            if self.state.get("hotspot"):
                if (not self.wifi_busy and network.hotspot_clients() == 0
                        and time.monotonic() - hotspot_since > HOTSPOT_RETRY):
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

            if self.wifi_busy:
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
