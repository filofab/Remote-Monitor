"""Wi-Fi e hotspot tramite NetworkManager (nmcli, mai attraverso una shell)."""
import re
import subprocess

IFACE = "wlan0"
HOTSPOT_CON = "PI5-Setup"


def _nmcli(*args, timeout=30):
    return subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout)


def _split_terse(line):
    """Divide una riga di `nmcli -t` rispettando i ':' scritti come '\\:'."""
    fields, cur, esc = [], "", False
    for ch in line:
        if esc:
            cur += ch
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            fields.append(cur)
            cur = ""
        else:
            cur += ch
    fields.append(cur)
    return fields


def connectivity():
    """'full' quando c'e' internet; con il controllo disattivato vale lo stato della rete."""
    try:
        state = _nmcli("-t", "-f", "CONNECTIVITY,STATE", "general", timeout=10).stdout.strip()
    except subprocess.TimeoutExpired:
        return "none"
    conn, _, st = state.partition(":")
    if conn == "unknown" and st.startswith("connected"):
        return "full"
    return conn or "none"


def wifi_info():
    """(ssid, ip) della connessione attiva su wlan0, oppure (None, None)."""
    out = _nmcli("-t", "-f", "GENERAL.CONNECTION,IP4.ADDRESS", "dev", "show", IFACE, timeout=10).stdout
    ssid = ip = None
    for line in out.splitlines():
        key, _, val = line.partition(":")
        if key == "GENERAL.CONNECTION" and val and val != "--":
            ssid = val
        elif key.startswith("IP4.ADDRESS") and val and ip is None:
            ip = val.split("/")[0]
    return ssid, ip


def lan_ip():
    """Primo IPv4 non di loopback e non Tailscale: serve per i QR code."""
    out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"],
                         capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split()
        if parts[1].startswith(("tailscale", "docker")):
            continue
        return parts[3].split("/")[0]
    return None


def scan():
    """Reti visibili, ordinate per segnale; una voce per SSID."""
    out = _nmcli("-t", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi", "list",
                 "ifname", IFACE, "--rescan", "auto", timeout=30).stdout
    best = {}
    for line in out.splitlines():
        f = _split_terse(line)
        if len(f) < 3 or not f[0] or f[0] == HOTSPOT_CON:
            continue
        signal = int(f[1]) if f[1].isdigit() else 0
        if f[0] not in best or signal > best[f[0]]["signal"]:
            best[f[0]] = {"ssid": f[0], "signal": signal, "secure": f[2] not in ("", "--")}
    return sorted(best.values(), key=lambda n: -n["signal"])


def connect(ssid, password):
    """Collega wlan0 a una rete; ritorna (ok, messaggio)."""
    args = ["dev", "wifi", "connect", ssid, "ifname", IFACE]
    if password:
        args += ["password", password]
    try:
        r = _nmcli(*args, timeout=60)
    except subprocess.TimeoutExpired:
        return False, "Tempo scaduto durante il collegamento"
    if r.returncode == 0:
        return True, "Collegato"
    msg = (r.stderr or r.stdout).strip().splitlines()
    return False, msg[-1] if msg else "Errore sconosciuto"


def ensure_hotspot(ssid, password):
    """Crea (o aggiorna) il profilo dell'hotspot: WPA2, DHCP per i client, 2,4 GHz."""
    exists = HOTSPOT_CON in _nmcli("-t", "-f", "NAME", "con", "show", timeout=10).stdout.splitlines()
    if not exists:
        _nmcli("con", "add", "type", "wifi", "ifname", IFACE, "con-name", HOTSPOT_CON,
               "ssid", ssid, "autoconnect", "no")
    _nmcli("con", "modify", HOTSPOT_CON,
           "802-11-wireless.ssid", ssid, "802-11-wireless.mode", "ap",
           "802-11-wireless.band", "bg", "802-11-wireless.channel", "6",
           "ipv4.method", "shared", "ipv6.method", "disabled",
           "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.proto", "rsn",
           "wifi-sec.pairwise", "ccmp", "wifi-sec.group", "ccmp",
           "wifi-sec.psk", password, "connection.autoconnect", "no")


def hotspot_up(ssid, password):
    ensure_hotspot(ssid, password)
    r = _nmcli("con", "up", HOTSPOT_CON, timeout=45)
    return r.returncode == 0


def hotspot_down():
    _nmcli("con", "down", HOTSPOT_CON, timeout=20)


def hotspot_clients():
    out = subprocess.run(["iw", "dev", IFACE, "station", "dump"], capture_output=True, text=True).stdout
    return len(re.findall(r"^Station ", out, re.M))


def autoconnect_known():
    """Lascia che NetworkManager riprovi le reti salvate."""
    _nmcli("dev", "set", IFACE, "autoconnect", "yes", timeout=10)
    _nmcli("dev", "connect", IFACE, timeout=40)
