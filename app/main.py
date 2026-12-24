"""PI5: il Raspberry come secondo schermo del PC (avviato da cage nel kiosk)."""
import ctypes
import os
import subprocess
import sys
import threading
import time

# La schermata non usa i portali, e GTK all'avvio li interroga: dopo un riavvio del kiosk, con il
# portale ancora bloccato, quella chiamata ha fermato l'avvio per 24 s (25/12/2026). Va impostato
# prima di importare Gtk. Moonlight invece li usa: per lui c'e' realign_portal().
os.environ["GDK_DEBUG"] = ",".join(filter(None, [os.environ.get("GDK_DEBUG"), "no-portals"]))

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

import network
from config import Config, State
from controller import Controller
from screen import StatusWindow
from web import Api, make_server, set_display_refresh

MDNS_NAME = "pi5.local"


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class MdnsAlias:
    """Pubblica pi5.local via Avahi, aggiornandolo quando cambia l'IP."""

    def __init__(self):
        self.group = None
        self.ip = None
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        except GLib.Error:
            self.bus = None

    def _call(self, path, iface, method, args=None, rtype=None):
        return self.bus.call_sync("org.freedesktop.Avahi", path, iface, method, args,
                                  GLib.VariantType(rtype) if rtype else None,
                                  Gio.DBusCallFlags.NONE, 5000, None)

    def update(self, ip):
        if not self.bus or ip == self.ip:
            return self.ip is not None
        try:
            if self.group is None:
                self.group = self._call("/", "org.freedesktop.Avahi.Server", "EntryGroupNew",
                                        rtype="(o)").unpack()[0]
            else:
                self._call(self.group, "org.freedesktop.Avahi.EntryGroup", "Reset")
            if ip:
                # flag 16 = AVAHI_PUBLISH_NO_REVERSE: il PTR dell'IP e' gia' del nome principale
                self._call(self.group, "org.freedesktop.Avahi.EntryGroup", "AddAddress",
                           GLib.Variant("(iiuss)", (-1, 0, 16, MDNS_NAME, ip)))
                self._call(self.group, "org.freedesktop.Avahi.EntryGroup", "Commit")
            self.ip = ip
            log(f"mDNS: {MDNS_NAME} -> {ip}")
        except GLib.Error as e:
            log(f"mDNS non disponibile: {e.message}")
            self.bus = None
        return self.ip is not None


def drop_ambient_caps():
    """pam_systemd (PAMName=login) da' alla sessione CAP_WAKE_ALARM nell'insieme ambient, che passa
    a tutti i figli: bwrap di Flatpak, non setuid, rifiuta di partire ("Unexpected capabilities but
    not setuid") e Moonlight esce con codice 1. Svuotarlo qui vale per ogni processo avviato dopo."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(47, 4, 0, 0, 0) != 0:      # PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL
            log(f"impossibile togliere le capability ambient (errno {ctypes.get_errno()})")
    except OSError as e:
        log(f"impossibile togliere le capability ambient: {e}")


def realign_portal():
    """Riporta il portale GTK, che Moonlight (Flatpak) interroga all'avvio, sul display di questo cage.

    Il portale e' un client Wayland del cage: quando il kiosk riparte muore con lui e, se viene
    riattivato prima che esista il nuovo display, resta "failed" ("cannot open display"). Allora le
    prime chiamate di Moonlight al portale aspettano i timeout D-Bus da 25 s: il 24/12/2026 il video
    e' arrivato dopo 88 s invece di 20. Solo nel kiosk: dentro GNOME il portale e' quello di GNOME.
    """
    display = os.environ.get("WAYLAND_DISPLAY")
    if not display or os.environ.get("XDG_CURRENT_DESKTOP"):
        return
    unit = "xdg-desktop-portal-gtk.service"
    for args in (["set-environment", f"WAYLAND_DISPLAY={display}"], ["reset-failed", unit],
                 ["start", unit]):
        try:
            subprocess.run(["systemctl", "--user", *args], capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as e:
            log(f"portale non riavviato: {e}")
            return


def main():
    drop_ambient_caps()
    realign_portal()                # prima che il controller avvii Moonlight
    config = Config()
    state = State()
    log(f"avvio; PIN della pagina: {state.web_pin}")

    try:
        from bt import Bluetooth
        bluetooth = Bluetooth(state)
    except Exception as e:
        log(f"Bluetooth non disponibile: {e!r}")
        bluetooth = None

    controller = Controller(config, state, log)
    controller.dry_run = "--no-stream" in sys.argv
    api = Api(config, state, controller, bluetooth, log)
    port = config["web_port"]
    server = make_server(api, port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log(f"pagina di configurazione sulla porta {port}")

    mdns = MdnsAlias()
    page = {"url": None}

    def refresh_url():
        ip = network.lan_ip()
        named = mdns.update(ip) and not state.get("hotspot")
        host = MDNS_NAME if named else ip
        page["url"] = f"http://{host}:{port}/" if host else None
        return True

    refresh_url()
    GLib.timeout_add_seconds(5, refresh_url)

    set_display_refresh(config["fps"], log)
    threading.Thread(target=controller.run, daemon=True).start()

    app = Gtk.Application(application_id="it.pi5.kiosk", flags=Gio.ApplicationFlags.NON_UNIQUE)

    def on_activate(app):
        win = StatusWindow(app, config, state, controller, lambda: page["url"])
        # niente fullscreen(): cage riempie gia' lo schermo, e la richiesta fatta prima
        # che la finestra sia mappata manda in crash cage 0.2.1 (assert in wlr_xdg_surface)
        win.present()

    app.connect("activate", on_activate)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
