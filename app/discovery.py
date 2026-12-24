"""Ricerca dei PC con Apollo (o Sunshine) nella rete locale, senza pacchetti in piu'.

Due strade in parallelo, poi una conferma:
- mDNS: Apollo annuncia il servizio _nvstream._tcp, lo stesso che usa Moonlight. Lo si chiede ad
  Avahi via D-Bus;
- scansione (solo con full=True): un tentativo di connessione alla porta 47989 di ogni indirizzo
  delle reti locali, fino a una /22. Serve quando la rete o Windows bloccano il multicast (reti per
  ospiti, rete "Pubblica" in Windows): la regola del firewall di Apollo vale per tutti i profili.
  In una rete aziendale o di un hotel puo' sembrare una scansione sospetta: il controller la usa
  in automatico solo sulle reti dove si e' gia' usato un PC, altrove solo dal pulsante della pagina;
- conferma: ogni indirizzo trovato deve rispondere a /serverinfo, che da' nome, UUID e codec.
"""
import errno
import html
import http.client
import ipaddress
import re
import selectors
import socket
import subprocess
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait

PORT = 47989                    # HTTP di Apollo/Sunshine
MDNS_SERVICE = "_nvstream._tcp"
MAX_SCAN_HOSTS = 1022           # fino a una /22; nelle reti piu' grandi solo mDNS
SCAN_TIMEOUT = 1.2              # secondi per gruppo di indirizzi: in LAN un PC risponde in pochi ms
SKIP_IFACES = ("lo", "tailscale", "docker", "veth", "br-", "virbr", "wg")


def serverinfo(address, timeout=2.0):
    """Testo di http://<address>:47989/serverinfo, oppure None."""
    try:
        with urllib.request.urlopen(f"http://{address}:{PORT}/serverinfo", timeout=timeout) as r:
            return r.read(8192).decode(errors="replace")
    except (OSError, ValueError, http.client.HTTPException):
        return None


def _field(text, tag):
    m = re.search(rf"<{tag}>([^<]*)</{tag}>", text)
    return html.unescape(m.group(1)).strip() if m else ""


def _clean(text):
    """Testo arrivato dalla rete: niente caratteri di controllo, lunghezza limitata."""
    return re.sub(r"[\x00-\x1f\x7f]", "", text)[:64].strip()


def parse_serverinfo(text):
    """{name, uuid, hevc} da /serverinfo, oppure None se non risponde Apollo/Sunshine."""
    if not text or "<root" not in text:
        return None
    uuid = _clean(_field(text, "uniqueid")).upper()
    name = _clean(_field(text, "hostname"))
    if not uuid and not name:
        return None
    codecs = _field(text, "ServerCodecModeSupport")
    return {
        "name": name or uuid[:8],
        "uuid": uuid,
        # bit SCM_HEVC: senza, Apollo ha solo l'encoder software H.264 e il Pi non lo decodifica
        "hevc": bool(int(codecs) & 0x100) if codecs.isdigit() else None,
    }


def local_networks():
    """[(interfaccia, IP del Pi, rete)] delle reti IPv4 locali, escluse VPN e container."""
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    nets = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[1].startswith(SKIP_IFACES):
            continue
        try:
            iface = ipaddress.ip_interface(parts[3])
        except ValueError:
            continue
        nets.append((parts[1], str(iface.ip), iface.network))
    return nets


def scan_port(hosts, port=PORT, timeout=SCAN_TIMEOUT, batch=256):
    """Indirizzi che accettano una connessione TCP sulla porta; a gruppi, senza thread."""
    found = []
    for i in range(0, len(hosts), batch):
        sel = selectors.DefaultSelector()
        for host in hosts[i:i + batch]:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            except OSError:
                break
            s.setblocking(False)
            if s.connect_ex((host, port)) in (0, errno.EINPROGRESS):
                sel.register(s, selectors.EVENT_WRITE, host)
            else:
                s.close()
        deadline = time.monotonic() + timeout
        while sel.get_map() and (left := deadline - time.monotonic()) > 0:
            for key, _ in sel.select(left):
                if key.fileobj.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                    found.append(key.data)
                sel.unregister(key.fileobj)
                key.fileobj.close()
        for key in list(sel.get_map().values()):   # nessuna risposta: indirizzo libero o filtrato
            sel.unregister(key.fileobj)
            key.fileobj.close()
        sel.close()
    return found


def mdns_browse(timeout=2.5, resolve_until=5.0):
    """Indirizzi IPv4 dei PC che annunciano _nvstream._tcp, chiesti ad Avahi via D-Bus."""
    try:
        from gi.repository import Gio, GLib
    except ImportError:
        return []
    start = time.monotonic()
    ctx = GLib.MainContext.new()
    ctx.push_thread_default()       # i segnali arrivano in questo thread, non nel ciclo di GTK
    bus = sub = None
    items, found = [], []
    st = {"path": None, "done": False}

    def call(path, iface, method, args=None, rtype=None):
        return bus.call_sync("org.freedesktop.Avahi", path, iface, method, args,
                             GLib.VariantType(rtype) if rtype else None,
                             Gio.DBusCallFlags.NONE, 3000, None)

    def on_signal(_conn, _sender, path, _iface, signal, params, *_):
        if path != st["path"]:
            return
        if signal == "ItemNew":
            items.append(params.unpack()[:5])
        elif signal in ("AllForNow", "Failure"):
            st["done"] = True

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        # Abbonamento ai segnali PRIMA di creare il browser: quelli emessi subito restano in coda
        # in ctx e vengono letti solo dopo, quando il percorso del browser e' gia' noto.
        sub = bus.signal_subscribe(None, "org.freedesktop.Avahi.ServiceBrowser", None, None, None,
                                   Gio.DBusSignalFlags.NONE, on_signal)
        # interfaccia -1 = tutte, protocollo 0 = IPv4
        st["path"] = call("/", "org.freedesktop.Avahi.Server", "ServiceBrowserNew",
                          GLib.Variant("(iissu)", (-1, 0, MDNS_SERVICE, "", 0)), "(o)").unpack()[0]
        while not st["done"] and time.monotonic() - start < timeout:
            if not ctx.iteration(False):
                time.sleep(0.05)
        for iface, proto, name, stype, domain in items[:16]:
            if time.monotonic() - start > resolve_until:
                break
            try:
                r = call("/", "org.freedesktop.Avahi.Server", "ResolveService",
                         GLib.Variant("(iisssiu)", (iface, proto, name, stype, domain, 0, 0)),
                         "(iissssisqaayu)").unpack()
                found.append(r[7])
            except GLib.Error:
                pass
    except GLib.Error:
        pass
    finally:
        if st["path"]:
            try:
                call(st["path"], "org.freedesktop.Avahi.ServiceBrowser", "Free")
            except GLib.Error:
                pass
        if sub is not None:
            bus.signal_unsubscribe(sub)
        ctx.pop_thread_default()
    return list(dict.fromkeys(found))


def _probe(address):
    return parse_serverinfo(serverinfo(address, timeout=2.5))


def _probe_all(addresses, timeout=4.0):
    """{indirizzo: info} per gli indirizzi a cui risponde Apollo, con un tempo massimo totale."""
    if not addresses:
        return {}
    ex = ThreadPoolExecutor(max_workers=min(16, len(addresses)))
    futures = {ex.submit(_probe, a): a for a in addresses}
    done, _ = wait(futures, timeout=timeout)
    ex.shutdown(wait=False, cancel_futures=True)
    return {futures[f]: f.result() for f in done if not f.exception() and f.result()}


def discover(full=True):
    """PC con Apollo raggiungibili dal Pi: con full=False solo quelli che si annunciano (mDNS).

    Ritorna {"pcs": [{name, uuid, hevc, address, addresses}], "networks": reti scansionate,
    "skipped": reti troppo grandi (solo mDNS), "full": full}. Un PC con piu' indirizzi (Wi-Fi e
    cavo) compare una volta sola, con gli indirizzi nell'ordine delle interfacce del Pi.
    """
    nets = local_networks()
    from_mdns = []
    t = threading.Thread(target=lambda: from_mdns.extend(mdns_browse()), daemon=True)
    t.start()
    hosts, scanned, skipped = [], [], []
    for _iface, ip, net in (nets if full else []):
        if net.num_addresses - 2 > MAX_SCAN_HOSTS:
            skipped.append(str(net))
            continue
        scanned.append(str(net))
        hosts += [str(h) for h in net.hosts() if str(h) != ip]
    found = scan_port(hosts) if hosts else []
    t.join(timeout=6)
    candidates = list(dict.fromkeys(found + list(from_mdns)))
    infos = _probe_all(candidates)

    def order(addr):
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return len(nets), addr
        return next((i for i, (_, _, net) in enumerate(nets) if ip in net), len(nets)), addr

    pcs = {}
    for addr in sorted(infos, key=order):
        info = infos[addr]
        pc = pcs.setdefault(info["uuid"] or info["name"], dict(info, addresses=[]))
        pc["addresses"].append(addr)
    for pc in pcs.values():
        pc["address"] = pc["addresses"][0]
    return {"pcs": sorted(pcs.values(), key=lambda p: p["name"].lower()),
            "networks": scanned, "skipped": skipped, "full": full}
