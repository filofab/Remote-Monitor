"""Schermata di stato a tutto schermo con i QR code (GTK 4)."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

try:
    import qrcode
except ImportError:         # prima dell'installazione dei pacchetti: solo testo
    qrcode = None

CSS = b"""
window { background: #0f1419; color: #e6e1cf; }
.title { font-size: 38px; font-weight: 700; color: #ffffff; }
.status { font-size: 30px; color: #7fd962; margin-top: 12px; }
.status.warn { color: #ffb454; }
.info { font-size: 22px; margin-top: 6px; }
.big { font-size: 26px; font-weight: 700; color: #ffffff; }
.hint { font-size: 20px; color: #a6accd; }
.callout { font-size: 26px; color: #0f1419; background: #ffb454; border-radius: 12px;
           padding: 16px 22px; margin-top: 18px; }
.error { font-size: 18px; color: #f07178; margin-top: 12px; }
.qrcap { font-size: 20px; margin-top: 10px; }
button.action { font-size: 24px; padding: 12px 28px; margin-top: 24px; }
"""

WAITING_MODES = {"starting", "waiting_pc", "connecting_wifi", "hotspot"}


def wifi_qr_text(ssid, password):
    esc = lambda s: "".join("\\" + c if c in '\\;,:"' else c for c in s)
    return f"WIFI:T:WPA;S:{esc(ssid)};P:{esc(password)};;"


def qr_texture(text, size=300):
    """Texture in scala di grigi del QR, a moduli interi (nessuna sfocatura)."""
    qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    cell = max(1, size // len(matrix))
    side = cell * len(matrix)
    rows = bytearray()
    for row in matrix:
        line = b"".join((b"\x00" if on else b"\xff") * cell for on in row)
        rows += line * cell
    return Gdk.MemoryTexture.new(side, side, Gdk.MemoryFormat.G8, GLib.Bytes.new(bytes(rows)), side)


class QrView(Gtk.Box):
    def __init__(self, caption):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.CENTER)
        self.text = None
        self.picture = Gtk.Picture(can_shrink=False)
        self.caption = Gtk.Label(label=caption, css_classes=["qrcap"], wrap=True,
                                 max_width_chars=26, justify=Gtk.Justification.CENTER)
        self.append(self.picture)
        self.append(self.caption)
        self.set_visible(False)     # finche' non c'e' un testo (set_text(None) non cambia niente)

    def set_text(self, text):
        if text == self.text:
            return
        self.text = text
        self.picture.set_paintable(qr_texture(text) if text and qrcode else None)
        self.set_visible(bool(text))


class StatusWindow(Gtk.ApplicationWindow):
    def __init__(self, app, config, state, controller, page_url):
        super().__init__(application=app, title="PI5")
        self.config, self.state, self.ctl, self.page_url = config, state, controller, page_url

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=60,
                       margin_top=60, margin_bottom=60, margin_start=80, margin_end=80)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=40, valign=Gtk.Align.CENTER)
        root.append(left)
        root.append(right)
        self.set_child(root)

        def label(css, **kw):
            lbl = Gtk.Label(xalign=0, wrap=True, css_classes=css, **kw)
            left.append(lbl)
            return lbl

        label(["title"], label="PI5 · Secondo schermo")
        self.status = label(["status"])
        self.network = label(["info"])
        self.pc_hint = label(["info"])         # PC trovati in rete quando quello scelto non risponde
        self.page = label(["info"], use_markup=True)
        self.hotspot = label(["info"], use_markup=True)
        self.callout = label(["callout"], use_markup=True)
        self.error = label(["error"])
        label(["hint"], label="Durante lo stream: Ctrl+Alt+Shift+Q chiude, Ctrl+Alt+Shift+S mostra le statistiche.")

        self.button = Gtk.Button(label="Riconnetti al PC", css_classes=["action", "suggested-action"],
                                 halign=Gtk.Align.START)
        self.button.connect("clicked", lambda *_: self.ctl.request_start())
        left.append(self.button)

        self.qr_wifi = QrView("1 · Collegati alla rete del Pi")
        self.qr_page = QrView("Apri la pagina di configurazione")
        right.append(self.qr_wifi)
        right.append(self.qr_page)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        self.refresh()
        GLib.timeout_add(1000, self.refresh)

    def _on_key(self, ctrl, keyval, keycode, mods):
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            self.ctl.request_start()
            return True
        return False

    def refresh(self):
        s = self.state.snapshot()
        cfg = self.config.snapshot()
        mode = s["mode"]

        self.status.set_label(s["message"] or "")
        if mode in WAITING_MODES:
            self.status.add_css_class("warn")
        else:
            self.status.remove_css_class("warn")

        if s["hotspot"]:
            self.network.set_label("Nessun Wi-Fi con internet: il Pi ha acceso la sua rete.")
            self.hotspot.set_markup(f"Rete <b>{GLib.markup_escape_text(cfg['hotspot_ssid'])}</b> · "
                                    f"password <b>{GLib.markup_escape_text(cfg['hotspot_password'])}</b>")
            self.hotspot.set_visible(True)
            self.qr_wifi.set_text(wifi_qr_text(cfg["hotspot_ssid"], cfg["hotspot_password"]))
            self.qr_page.caption.set_label("2 · Apri la pagina di configurazione")
        else:
            net = f"Wi-Fi: {s['ssid']}" if s["ssid"] else "Wi-Fi: non collegato"
            ip = f"   ·   IP {s['ip']}" if s["ip"] else ""
            self.network.set_label(f"{net}{ip}   ·   PC: {cfg['host'] or 'da abbinare'}")
            self.hotspot.set_visible(False)
            self.qr_wifi.set_text(None)
            self.qr_page.caption.set_label("Apri la pagina di configurazione")

        hint = s["pc_hint"] if mode in ("waiting_pc", "starting") and not s["hotspot"] else None
        self.pc_hint.set_label(hint or "")     # testo semplice: i nomi dei PC arrivano dalla rete
        self.pc_hint.set_visible(bool(hint))

        url = self.page_url()
        page = f"Configurazione: <b>{GLib.markup_escape_text(url or '...')}</b>"
        if url and s["ip"] and s["ip"] not in url:
            # pi5.local non si apre da tutti i telefoni (molti Android): anche l'indirizzo IP
            alt = f"http://{s['ip']}:{cfg['web_port']}/"
            page += f" oppure <b>{GLib.markup_escape_text(alt)}</b>"
        self.page.set_markup(page + f"   ·   PIN <b>{self.state.web_pin}</b>")
        self.qr_page.set_text(url)

        callout = None
        pairing = s["pairing"]
        if pairing and pairing.get("status") == "waiting":
            callout = (f"Su {GLib.markup_escape_text(pairing.get('hostname', ''))} apri Apollo, scheda "
                       f"<b>PIN Pairing</b> (non OTP), e inserisci il PIN <b>{pairing['pin']}</b>")
        elif s["bt_code"]:
            callout = f"Digita <b>{s['bt_code']}</b> sulla tastiera Bluetooth e premi Invio"
        self.callout.set_markup(callout or "")
        self.callout.set_visible(bool(callout))

        self.error.set_label(f"Ultimo errore: {s['last_error']}" if s["last_error"] else "")
        self.error.set_visible(bool(s["last_error"]))
        self.button.set_visible(mode in ("stopped", "waiting_pc"))
        return True
