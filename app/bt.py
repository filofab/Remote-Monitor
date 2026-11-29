"""Bluetooth tramite BlueZ su D-Bus: ricerca, abbinamento e agente per i codici."""
import re
import secrets
import subprocess
import threading
import time

from gi.repository import Gio, GLib

BLUEZ = "org.bluez"
AGENT_PATH = "/pi5/agent"
MAC_RE = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")

AGENT_XML = """
<node>
  <interface name="org.bluez.Agent1">
    <method name="Release"/>
    <method name="RequestPinCode"><arg type="o" direction="in"/><arg type="s" direction="out"/></method>
    <method name="DisplayPinCode"><arg type="o" direction="in"/><arg type="s" direction="in"/></method>
    <method name="RequestPasskey"><arg type="o" direction="in"/><arg type="u" direction="out"/></method>
    <method name="DisplayPasskey"><arg type="o" direction="in"/><arg type="u" direction="in"/><arg type="q" direction="in"/></method>
    <method name="RequestConfirmation"><arg type="o" direction="in"/><arg type="u" direction="in"/></method>
    <method name="RequestAuthorization"><arg type="o" direction="in"/></method>
    <method name="AuthorizeService"><arg type="o" direction="in"/><arg type="s" direction="in"/></method>
    <method name="Cancel"/>
  </interface>
</node>
"""


class Bluetooth:
    def __init__(self, state):
        self.state = state
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        self.pair_window_until = 0.0      # l'agente accetta solo abbinamenti chiesti dalla pagina
        self.busy = {}                    # indirizzo -> "pairing" | "connecting" | errore
        self._register_agent()

    # --- D-Bus di basso livello -------------------------------------------------
    def _call(self, path, iface, method, args=None, rtype=None, timeout=15000):
        return self.bus.call_sync(BLUEZ, path, iface, method, args,
                                  GLib.VariantType(rtype) if rtype else None,
                                  Gio.DBusCallFlags.NONE, timeout, None)

    def _objects(self):
        r = self._call("/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
                       rtype="(a{oa{sa{sv}}})")
        return r.unpack()[0]

    def _adapter(self):
        for path, ifaces in self._objects().items():
            if "org.bluez.Adapter1" in ifaces:
                return path
        return None

    def _set_prop(self, path, iface, name, value):
        self._call(path, "org.freedesktop.DBus.Properties", "Set",
                   GLib.Variant("(ssv)", (iface, name, value)))

    def _device_path(self, address):
        if not MAC_RE.match(address or ""):
            raise ValueError("Indirizzo Bluetooth non valido")
        for path, ifaces in self._objects().items():
            dev = ifaces.get("org.bluez.Device1")
            if dev and dev.get("Address") == address:
                return path
        raise ValueError("Dispositivo non trovato")

    # --- agente -----------------------------------------------------------------
    def _register_agent(self):
        info = Gio.DBusNodeInfo.new_for_xml(AGENT_XML).interfaces[0]
        self.bus.register_object(AGENT_PATH, info, self._agent_call, None, None)
        try:
            self._call("/org/bluez", "org.bluez.AgentManager1", "RegisterAgent",
                       GLib.Variant("(os)", (AGENT_PATH, "KeyboardDisplay")))
            self._call("/org/bluez", "org.bluez.AgentManager1", "RequestDefaultAgent",
                       GLib.Variant("(o)", (AGENT_PATH,)))
        except GLib.Error as e:
            self.state.set(last_error=f"Agente Bluetooth: {e.message}")

    def _window_open(self):
        return time.monotonic() < self.pair_window_until

    def _agent_call(self, conn, sender, path, iface, method, params, invocation):
        reject = lambda: invocation.return_dbus_error("org.bluez.Error.Rejected", "Rifiutato")
        if method in ("Release", "Cancel"):
            self.state.set(bt_code=None)
            return invocation.return_value(None)
        if not self._window_open() and method != "AuthorizeService":
            return reject()
        if method == "RequestPinCode":
            pin = f"{secrets.randbelow(10**6):06d}"
            self.state.set(bt_code=pin)
            return invocation.return_value(GLib.Variant("(s)", (pin,)))
        if method == "RequestPasskey":
            key = secrets.randbelow(10**6)
            self.state.set(bt_code=f"{key:06d}")
            return invocation.return_value(GLib.Variant("(u)", (key,)))
        if method == "DisplayPinCode":
            self.state.set(bt_code=params.unpack()[1])
            return invocation.return_value(None)
        if method == "DisplayPasskey":
            self.state.set(bt_code=f"{params.unpack()[1]:06d}")
            return invocation.return_value(None)
        if method in ("RequestConfirmation", "RequestAuthorization"):
            return invocation.return_value(None)
        if method == "AuthorizeService":
            dev_path = params.unpack()[0]
            try:
                props = self._objects().get(dev_path, {}).get("org.bluez.Device1", {})
            except GLib.Error:
                props = {}
            if props.get("Trusted") or self._window_open():
                return invocation.return_value(None)
            return reject()
        return reject()

    # --- operazioni usate dalla pagina -------------------------------------------
    def devices(self):
        out = []
        for path, ifaces in self._objects().items():
            d = ifaces.get("org.bluez.Device1")
            if not d:
                continue
            name = d.get("Alias") or d.get("Name")
            if not name and not d.get("Paired"):
                continue        # i dispositivi senza nome sono rumore
            out.append({
                "address": d.get("Address"),
                "name": name or d.get("Address"),
                "icon": d.get("Icon", ""),
                "paired": bool(d.get("Paired")),
                "connected": bool(d.get("Connected")),
                "rssi": d.get("RSSI"),
                "busy": self.busy.get(d.get("Address")),
            })
        out.sort(key=lambda x: (not x["connected"], not x["paired"], -(x["rssi"] or -999)))
        return out

    def discovering(self):
        a = self._adapter()
        return bool(a and self._objects()[a]["org.bluez.Adapter1"].get("Discovering"))

    def discover(self, seconds=40):
        adapter = self._adapter()
        if not adapter:
            raise ValueError("Nessun adattatore Bluetooth")
        self._set_prop(adapter, "org.bluez.Adapter1", "Powered", GLib.Variant("b", True))
        self._set_prop(adapter, "org.bluez.Adapter1", "Pairable", GLib.Variant("b", True))
        try:
            self._call(adapter, "org.bluez.Adapter1", "StartDiscovery")
        except GLib.Error as e:
            if "InProgress" not in e.message:
                raise
        def stop():
            time.sleep(seconds)
            try:
                self._call(adapter, "org.bluez.Adapter1", "StopDiscovery")
            except GLib.Error:
                pass
        threading.Thread(target=stop, daemon=True).start()

    def pair(self, address):
        path = self._device_path(address)
        def work():
            self.busy[address] = "pairing"
            self.pair_window_until = time.monotonic() + 90
            try:
                props = self._objects()[path]["org.bluez.Device1"]
                if not props.get("Paired"):
                    self._call(path, "org.bluez.Device1", "Pair", timeout=90000)
                self._set_prop(path, "org.bluez.Device1", "Trusted", GLib.Variant("b", True))
                self.busy[address] = "connecting"
                self._call(path, "org.bluez.Device1", "Connect", timeout=30000)
                self.busy.pop(address, None)
            except GLib.Error as e:
                self.busy[address] = "Errore: " + e.message.split(":")[-1].strip()
            finally:
                self.pair_window_until = 0
                self.state.set(bt_code=None)
        threading.Thread(target=work, daemon=True).start()

    def connect(self, address):
        path = self._device_path(address)
        threading.Thread(target=lambda: self._safe(path, "Connect"), daemon=True).start()

    def disconnect(self, address):
        self._safe(self._device_path(address), "Disconnect")

    def _safe(self, path, method):
        try:
            self._call(path, "org.bluez.Device1", method, timeout=30000)
        except GLib.Error:
            pass

    def remove(self, address):
        path = self._device_path(address)
        self._call(self._adapter(), "org.bluez.Adapter1", "RemoveDevice", GLib.Variant("(o)", (path,)))


def bluetooth_audio_active():
    """True se l'uscita audio predefinita di PipeWire e' un dispositivo Bluetooth."""
    try:
        out = subprocess.run(["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "bluez" in out
