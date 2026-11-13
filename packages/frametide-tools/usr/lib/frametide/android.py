#!/usr/bin/python3
"""Frametide Android-Emulator – startet Android im Container und zeigt den Bildschirm per scrcpy.

Das Fenster ist der Schalter: solange es offen ist, läuft Android; schließen beendet den Container.
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devtools  # noqa: E402
import frametide_common as ft  # noqa: E402
from frametide_common import Adw, Gio, GLib, Gtk, _  # noqa: E402

BOOT_TIMEOUT = 8 * 60  # Sekunden; der erste Start legt das Gerät an und dauert am längsten


class AndroidWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=_("Android-Emulator"), default_width=460, default_height=520)
        self.serial, self.scrcpy, self.waited, self.lines = None, None, 0, []
        self.starting = self.closing = False
        self.status = Adw.StatusPage(icon_name="frametide-android", vexpand=True)
        self.spinner = ft.WaveSpinner(32)
        self.buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, halign=Gtk.Align.CENTER)
        self.screen_btn = Gtk.Button(label=_("Bildschirm öffnen"), css_classes=["suggested-action", "pill"])
        self.screen_btn.connect("clicked", lambda _b: self.open_screen())
        self.stop_btn = Gtk.Button(label=_("Android beenden"), css_classes=["pill"])
        self.stop_btn.connect("clicked", lambda _b: self.close())
        self.buttons.append(self.spinner)
        self.buttons.append(self.screen_btn)
        self.buttons.append(self.stop_btn)
        self.status.set_child(self.buttons)

        view = Adw.ToolbarView(content=self.status)
        view.add_top_bar(Adw.HeaderBar())
        self.set_content(view)
        self.connect("close-request", self.on_close)
        GLib.idle_add(self.start)

    def show(self, title, text, busy=False, ready=False, icon="frametide-android"):
        self.status.set_icon_name(icon)
        self.status.set_title(title)
        self.status.set_description(text)
        self.spinner.set_visible(busy)
        self.screen_btn.set_visible(ready)
        self.stop_btn.set_visible(busy or ready)

    def fail(self, text):
        self.show(_("Android startet nicht"), text, icon="dialog-warning-symbolic")

    # --------------------------------------------------------------- Ablauf
    def start(self):
        problem = devtools.kvm_problem()
        missing = [tool for tool in ("podman", "adb", "scrcpy") if not shutil.which(tool)]
        if problem:
            self.fail(problem)
        elif missing:
            self.fail(_("Es fehlt: {tools}. Entferne den Android-Emulator im Store und installiere ihn neu.")
                      .format(tools=", ".join(missing)))
        elif devtools.android_running():
            self.wait_for_boot()
        else:
            self.show(_("Android wird gestartet …"), _("Der Container startet. Gibt es ein neues Image, "
                                                      "wird es zuerst geladen."), busy=True)
            self.starting = True
            ft.Task(devtools.android_container_argv("run"), on_line=self.on_line, on_done=self.on_started)
        return False

    def on_line(self, line):
        if line.strip():
            self.lines.append(line.strip())
        if "Copying blob" in line:
            self.status.set_description(_("Neues Android-Image wird geladen (ca. 2,7 GB) …"))

    def on_started(self, status):
        self.starting = False
        if self.closing:  # während des Starts geschlossen: jetzt beenden
            self.stop_container()
            self.get_application().release()
            self.destroy()
            return
        if status != 0:
            self.fail(self.lines[-1] if self.lines else _("Fehlercode {code}").format(code=status))
            return
        self.wait_for_boot()

    def wait_for_boot(self):
        self.show(_("Android bootet …"), _("Beim ersten Start wird das Gerät angelegt – das dauert ein bis "
                                          "zwei Minuten, danach geht es schneller."), busy=True)
        self.waited = 0
        GLib.timeout_add_seconds(3, self.poll)

    def poll(self):
        out = []
        ft.Task(devtools.android_boot_check_argv(), on_line=out.append,
                on_done=lambda _s: self.on_poll(" ".join(out).split()))
        return False

    def on_poll(self, words):
        if self.get_application() is None:
            return  # Fenster wurde inzwischen geschlossen
        if len(words) == 2 and words[1] == "1":
            self.serial = words[0]
            self.show(_("Android läuft"),
                      _("adb: {address} – Android Studio findet den Emulator automatisch.\n"
                        "Fenster schließen beendet Android.").format(address=devtools.ANDROID_ADB), ready=True)
            self.open_screen()
            return
        self.waited += 3
        if self.waited >= BOOT_TIMEOUT:
            self.fail(_("Android ist nach {minutes} Minuten nicht fertig. Log: podman logs {name}")
                      .format(minutes=BOOT_TIMEOUT // 60, name=devtools.ANDROID_CONTAINER))
            return
        GLib.timeout_add_seconds(3, self.poll)

    def open_screen(self):
        if self.scrcpy is not None or not self.serial:
            return
        self.scrcpy = Gio.Subprocess.new(["scrcpy", "-s", self.serial, "--window-title=Android"],
                                         Gio.SubprocessFlags.NONE)
        self.screen_btn.set_sensitive(False)
        self.scrcpy.wait_async(None, self.on_screen_closed)

    def on_screen_closed(self, proc, result):
        proc.wait_finish(result)
        self.scrcpy = None
        self.screen_btn.set_sensitive(True)

    def on_close(self, _window):
        if self.starting:
            # podman run läuft noch – unsichtbar weiterlaufen lassen und danach beenden
            self.closing = True
            self.set_visible(False)
            self.get_application().hold()
            return True
        if self.scrcpy is not None:
            self.scrcpy.force_exit()
        self.stop_container()
        return False

    def stop_container(self):
        # Im Hintergrund beenden; der Container bleibt angelegt, die Daten im Volume
        Gio.Subprocess.new(["podman", "stop", "-t", "10", devtools.ANDROID_CONTAINER],
                           Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE)


class AndroidApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id="org.frametide.Android", flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        ft.load_css()
        (self.props.active_window or AndroidWindow(self)).present()


if __name__ == "__main__":
    sys.exit(AndroidApp().run(sys.argv))
