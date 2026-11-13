#!/usr/bin/python3
"""Frametide Store – kuratierte Apps (Ubuntu, Flathub, ArtCraft) mit einem Klick."""
import json
import os
import shlex
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devtools  # noqa: E402
import frametide_common as ft  # noqa: E402
from frametide_common import Adw, Gio, Gtk, _  # noqa: E402

SOURCE_LABEL = {"apt": "Ubuntu", "flatpak": "Flathub", "craft": "ArtCraft", "devbox": "Container",
                "vendor": _("Hersteller"), "github": "GitHub", "android": "Container"}
# Apps mit „Öffnen“ als Hauptknopf und eigenem „Entfernen“
CONTAINER_SOURCES = ("devbox", "android")


def set_extension_enabled(uuid, enabled):
    """GNOME-Shell-Erweiterung in den Benutzereinstellungen ein- oder ausschalten."""
    settings = Gio.Settings(schema_id="org.gnome.shell")
    on = [u for u in settings.get_strv("enabled-extensions") if u != uuid]
    off = [u for u in settings.get_strv("disabled-extensions") if u != uuid]
    (on if enabled else off).append(uuid)
    settings.set_strv("enabled-extensions", on)
    settings.set_strv("disabled-extensions", off)


class AppCard(Gtk.Box):
    def __init__(self, store, app):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=14,
                         css_classes=["card", "ft-card"], valign=Gtk.Align.START,
                         width_request=280)
        self.store, self.app = store, app
        self.append(ft.icon_widget(app["icon"], 52, app["id"]))

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True,
                       valign=Gtk.Align.CENTER)
        text.append(Gtk.Label(label=ft.localized(app, "name"), xalign=0, css_classes=["heading"],
                              wrap=True, lines=2, ellipsize=3, max_width_chars=15, width_chars=12))
        text.append(Gtk.Label(label=ft.localized(app, "summary"), xalign=0, wrap=True, lines=2,
                              ellipsize=3, css_classes=["dim-label", "caption"],
                              max_width_chars=17, width_chars=16))
        badges = Gtk.Box(spacing=6, halign=Gtk.Align.START)
        badges.append(Gtk.Label(label=app.get("label") or SOURCE_LABEL[app["source"]],
                                  css_classes=["ft-badge", "caption"]))
        if app.get("experimental"):
            badges.append(Gtk.Label(label=_("Experimentell"), css_classes=["ft-badge", "caption", "warning"]))
        text.append(badges)
        self.append(text)

        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.CENTER)
        self.button = Gtk.Button(width_request=104)
        self.button.connect("clicked", self.on_clicked)
        actions.append(self.button)
        # Container: zusätzlich „Entfernen“, weil der Hauptknopf „Öffnen“ ist
        self.remove_btn = Gtk.Button(label=_("Entfernen"), css_classes=["flat", "caption"], visible=False)
        self.remove_btn.connect("clicked", lambda _b: self.store.confirm_remove(self.app))
        actions.append(self.remove_btn)
        self.append(actions)
        self.update()

    def installed(self):
        return self.store.is_installed(self.app)

    def update(self):
        busy = self.store.busy_id == self.app["id"]
        queued = self.app["id"] in self.store.queue_ids()
        container = self.app["source"] in CONTAINER_SOURCES
        self.remove_btn.set_visible(container and self.installed() and not (busy or queued))
        if busy or queued:
            box = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
            box.append(ft.WaveSpinner(18) if busy else Gtk.Image(icon_name="content-loading-symbolic"))
            pct = self.store.progress if busy else None
            box.append(Gtk.Label(label=(f"{pct} %" if pct is not None else _("Läuft …")) if busy else _("Wartet")))
            self.button.set_child(box)
            self.button.set_sensitive(False)
            self.button.set_css_classes([])
        elif self.installed() and container:
            self.button.set_child(None)
            self.button.set_label(_("Öffnen"))
            self.button.set_sensitive(True)
            self.button.set_css_classes(["suggested-action"])
        elif self.installed():
            self.button.set_child(None)
            self.button.set_label(_("Entfernen"))
            self.button.set_sensitive(True)
            self.button.set_css_classes(["flat"])
        else:
            self.button.set_child(None)
            self.button.set_label(_("Installieren"))
            self.button.set_sensitive(True)
            self.button.set_css_classes(["suggested-action"])

    def on_clicked(self, _button):
        if self.installed() and self.app["source"] == "devbox":
            self.store.open_container(self.app)
        elif self.installed() and self.app["source"] == "android":
            Gio.Subprocess.new(["frametide-android"], Gio.SubprocessFlags.NONE)
        elif self.installed():
            self.store.confirm_remove(self.app)
        elif self.app["source"] == "android" and devtools.kvm_problem():
            self.store.explain(_("{app} braucht Virtualisierung").format(app=self.app["name"]),
                               devtools.kvm_problem())
        elif self.app.get("experimental"):
            self.store.confirm_experimental(self.app)
        else:
            self.store.enqueue(self.app, "install")


class StoreWindow(Adw.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application, title="Frametide Store",
                         default_width=1180, default_height=760)
        with open(os.path.join(ft.DATA_DIR, "store", "catalog.json")) as f:
            self.catalog = json.load(f)
        self.apps = [a for c in self.catalog["categories"] for a in c["apps"]]
        self.cards, self.queue, self.busy_id, self.progress = [], [], None, None
        self.refresh_state()

        self.toasts = Adw.ToastOverlay()
        split = Adw.NavigationSplitView(sidebar_width_fraction=0.22, min_sidebar_width=220)
        split.set_sidebar(self.build_sidebar())
        split.set_content(self.build_content())
        self.toasts.set_child(split)
        self.set_content(self.toasts)
        self.sidebar.select_row(self.sidebar.get_row_at_index(0))

    # -------------------------------------------------------------- Aufbau
    def build_sidebar(self):
        self.sidebar = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.pages = [("discover", _("Entdecken"), "starred-symbolic")]
        self.pages += [(c["id"], ft.localized(c, "name"), c["icon"]) for c in self.catalog["categories"]]
        self.pages += [("installed", _("Installiert"), "emblem-ok-symbolic")]
        for _id, name, icon in self.pages:
            row = Gtk.Box(spacing=12, margin_start=6, margin_top=6, margin_bottom=6)
            row.append(Gtk.Image.new_from_icon_name(icon))
            row.append(Gtk.Label(label=name, xalign=0))
            self.sidebar.append(row)
        self.sidebar.connect("row-selected", self.on_page_selected)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar(title_widget=Adw.WindowTitle(title="Store")))
        view.set_content(Gtk.ScrolledWindow(child=self.sidebar))
        return Adw.NavigationPage(title="Store", child=view)

    def build_content(self):
        self.search = Gtk.SearchEntry(placeholder_text=_("Apps suchen – auch auf ganz Flathub"),
                                      width_request=380)
        self.search.connect("search-changed", self.on_search)
        header = Adw.HeaderBar(title_widget=self.search)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                            margin_top=24, margin_bottom=32, margin_start=24, margin_end=24)
        clamp = Adw.Clamp(maximum_size=1200, child=self.body)
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(Gtk.ScrolledWindow(child=clamp, vexpand=True,
                                            hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.content_page = Adw.NavigationPage(title=_("Entdecken"), child=view)
        return self.content_page

    def clear(self):
        while child := self.body.get_first_child():
            self.body.remove(child)
        self.cards = []

    def section(self, title, apps, subtitle=None):
        if title:
            self.body.append(Gtk.Label(label=title, xalign=0, css_classes=["title-2"]))
        if subtitle:
            self.body.append(Gtk.Label(label=subtitle, xalign=0, wrap=True, css_classes=["dim-label"]))
        grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                           min_children_per_line=1, max_children_per_line=3,
                           column_spacing=12, row_spacing=12)
        for app in apps:
            card = AppCard(self, app)
            self.cards.append(card)
            grid.append(card)
        self.body.append(grid)
        return grid

    def show_page(self, page_id):
        self.clear()
        if page_id == "discover":
            self.content_page.set_title(_("Entdecken"))
            hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["ft-hero"])
            hero.append(Gtk.Label(label=_("Willkommen im Frametide Store"), xalign=0,
                                  css_classes=["title-1"]))
            hero.append(Gtk.Label(label=_("Spiele, Kreativ-Apps, Office und Werkzeuge – geprüft und "
                                          "mit einem Klick installiert."), xalign=0, wrap=True))
            self.body.append(hero)
            self.section(_("Empfohlen"), [a for a in self.apps if a.get("featured")])
            craft = [a for a in self.apps if a["source"] == "craft" and not self.is_installed(a)]
            if craft:
                row = Adw.ActionRow(title=_("Komplettes ArtCraft-Paket installieren"),
                                    subtitle=_("{n} weitere Craft-Apps (Foto, Video, Vektor, Audio, CAD …)")
                                    .format(n=len(craft)))
                row.add_prefix(Gtk.Image.new_from_icon_name("applications-graphics-symbolic"))
                btn = Gtk.Button(label=_("Alle installieren"), valign=Gtk.Align.CENTER,
                                 css_classes=["suggested-action"])
                btn.connect("clicked", lambda _b: [self.enqueue(a, "install") for a in craft])
                row.add_suffix(btn)
                box = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
                box.append(row)
                self.body.append(box)
        elif page_id == "installed":
            self.content_page.set_title(_("Installiert"))
            apps = [a for a in self.apps if self.is_installed(a)]
            self.section(None, apps, _("Aus dem Store installierte Apps. Updates gibt es im Frametide Center."))
        else:
            cat = next(c for c in self.catalog["categories"] if c["id"] == page_id)
            self.content_page.set_title(ft.localized(cat, "name"))
            self.section(ft.localized(cat, "name"), cat["apps"])

    # ------------------------------------------------------------- Status
    def refresh_state(self):
        apt = [a.get("package", a["ref"]) for a in self.apps if a["source"] in ("apt", "craft", "vendor")]
        self.apt_installed = ft.apt_installed(apt)
        self.flatpak_installed = ft.flatpak_installed()
        names = ft.run(["podman", "ps", "-a", "--format", "{{.Names}}"]) if shutil.which("podman") else ""
        self.containers = set(names.split())

    def is_installed(self, app):
        if app["source"] == "flatpak":
            return app["ref"] in self.flatpak_installed
        if app["source"] in CONTAINER_SOURCES:
            return app["ref"] in self.containers
        if app["source"] == "github":
            return os.path.exists(f"/opt/frametide/tools/{app['ref']}/VERSION")
        return app.get("package", app["ref"]) in self.apt_installed

    def queue_ids(self):
        return {a["id"] for a, _action in self.queue}

    def update_cards(self):
        for card in self.cards:
            card.update()

    # ------------------------------------------------------- Installation
    def enqueue(self, app, action):
        if app["id"] in self.queue_ids() or self.busy_id == app["id"]:
            return
        self.queue.append((app, action))
        self.update_cards()
        if self.busy_id is None:
            self.next_job()

    def next_job(self):
        if not self.queue:
            self.busy_id = None
            self.update_cards()
            return
        app, action = self.queue.pop(0)
        self.busy_id = app["id"]
        self.update_cards()
        src, ref = app["source"], app["ref"]
        if src == "flatpak":
            argv = (["flatpak", "install", "--system", "-y", "--noninteractive", "flathub", ref]
                    if action == "install" else ["flatpak", "uninstall", "--system", "-y", "--noninteractive", ref])
        elif src == "devbox" and action == "install":
            create = ["distrobox", "create", "--yes", "--name", ref, "--image", app["image"]]
            if app.get("nvidia"):
                create.append("--nvidia")
            # Erst anlegen, dann einmal betreten: lädt das Image und richtet den Container vollständig ein
            argv = ["sh", "-c", f"{shlex.join(create)} && distrobox enter {shlex.quote(ref)} -- true"]
        elif src == "devbox":
            argv = ["distrobox", "rm", "--force", ref]
        elif src == "android" and action == "install":
            # Fehlende Werkzeuge (adb, scrcpy …) aus „apt“; das Anlegen lädt das Image (ca. 2,7 GB)
            missing = [pkg for pkg in app.get("apt", []) if not shutil.which(pkg)]
            steps = [shlex.join(ft.helper_argv("install", *missing))] if missing else []
            steps.append(shlex.join(devtools.android_container_argv("create")))
            argv = ["sh", "-c", " && ".join(steps)]
        elif src == "android":
            argv = devtools.android_remove_argv()
        elif src == "craft" and action == "install":
            argv = ft.helper_argv("craft-install", ref)
        elif src == "vendor" and action == "install":
            argv = ft.helper_argv("vendor-install", ref)
        elif src == "vendor":
            argv = ft.helper_argv("remove", app.get("package", ref))
        elif src == "github":
            argv = ft.helper_argv("tool-install" if action == "install" else "tool-remove", ref)
        else:
            argv = ft.helper_argv("install" if action == "install" else "remove", ref)
        self.last_lines, self.progress = [], None
        ft.Task(argv, on_line=self.on_job_line,
                on_done=lambda status: self.job_done(app, action, status))

    def on_job_line(self, line):
        pct = ft.progress_of(line)
        if pct is not None:
            if pct != self.progress:
                self.progress = pct
                self.update_cards()
            return  # Statuszeilen nicht als Fehlermeldung anzeigen
        if line.strip():
            self.last_lines.append(line)

    def job_done(self, app, action, status):
        self.refresh_state()
        if app["source"] == "android":
            devtools.android_menu_entry(self.is_installed(app))
        if status == 0 and app.get("gnome_extension"):
            # GNOME-Erweiterung für diesen Benutzer ein-/ausschalten; geladen wird sie nach dem Neuanmelden
            set_extension_enabled(app["gnome_extension"], action == "install")
            if action == "install":
                self.relogin_hint(app)
            else:
                self.toasts.add_toast(Adw.Toast(title=_("{app} wurde entfernt").format(app=app["name"]), timeout=3))
        elif status == 0:
            text = _("{app} wurde installiert") if action == "install" else _("{app} wurde entfernt")
            self.toasts.add_toast(Adw.Toast(title=text.format(app=app["name"]), timeout=3))
        elif status in (126, 127) and not self.last_lines:
            self.toasts.add_toast(Adw.Toast(title=_("Abgebrochen"), timeout=3))
        else:
            # Die eigentliche Ursache steht in apts „E:“-Zeile, nicht in der letzten Zeile (dem Befehl)
            errors = [l.strip() for l in self.last_lines if l.lstrip().startswith(("E:", "dpkg:", "Fehler:"))]
            reason = (errors[-1] if errors else self.last_lines[-1] if self.last_lines
                      else _("Fehlercode {code}").format(code=status))
            self.toasts.add_toast(Adw.Toast(title=f"{app['name']}: {reason}", timeout=6))
        self.next_job()

    def relogin_hint(self, app):
        dialog = Adw.MessageDialog(
            transient_for=self, heading=_("{app} ist installiert").format(app=app["name"]),
            body=_("Einmal ab- und wieder anmelden – danach erscheint es oben rechts in den Schnelleinstellungen."))
        dialog.add_response("later", _("Später"))
        dialog.add_response("logout", _("Jetzt abmelden"))
        dialog.set_response_appearance("logout", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", lambda _d, r: r == "logout" and Gio.Subprocess.new(
            ["gnome-session-quit", "--logout"], Gio.SubprocessFlags.NONE))
        dialog.present()

    def open_container(self, app):
        for argv in (["xdg-terminal-exec", "distrobox", "enter", app["ref"]],
                     ["ptyxis", "--new-window", "--", "distrobox", "enter", app["ref"]],
                     ["gnome-terminal", "--", "distrobox", "enter", app["ref"]]):
            if shutil.which(argv[0]):
                Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE)
                return
        self.toasts.add_toast(Adw.Toast(title=_("Kein Terminal gefunden"), timeout=4))

    def explain(self, heading, body):
        dialog = Adw.MessageDialog(transient_for=self, heading=heading, body=body)
        dialog.add_response("ok", _("OK"))
        dialog.present()

    def confirm_experimental(self, app):
        dialog = Adw.MessageDialog(
            transient_for=self, heading=_("{app} ist experimentell").format(app=app["name"]),
            body=ft.localized(app, "warning") if app.get("warning") else
            _("Diese Software ist noch sehr neu. Sie kann Fehler haben – bei Problemen einfach wieder entfernen."))
        dialog.add_response("cancel", _("Abbrechen"))
        dialog.add_response("install", _("Trotzdem installieren"))
        dialog.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", lambda _d, r: r == "install" and self.enqueue(app, "install"))
        dialog.present()

    def confirm_remove(self, app):
        body = (_("Das Android-Gerät samt installierter Apps wird gelöscht, rund 6 GB werden frei.")
                if app["source"] == "android" else _("Deine eigenen Dateien bleiben erhalten."))
        dialog = Adw.MessageDialog(transient_for=self, heading=_("{app} entfernen?").format(app=app["name"]),
                                   body=body)
        dialog.add_response("cancel", _("Abbrechen"))
        dialog.add_response("remove", _("Entfernen"))
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda _d, r: r == "remove" and self.enqueue(app, "remove"))
        dialog.present()

    # --------------------------------------------------------------- Suche
    def on_page_selected(self, _box, row):
        if row is not None:
            self.search.set_text("")
            self.show_page(self.pages[row.get_index()][0])

    def on_search(self, entry):
        text = entry.get_text().strip().lower()
        if not text:
            row = self.sidebar.get_selected_row()
            self.show_page(self.pages[row.get_index()][0] if row else "discover")
            return
        self.clear()
        self.content_page.set_title(_("Suche"))
        hits = [a for a in self.apps
                if text in " ".join((a["name"], a["summary"], a.get("summary_en", ""))).lower()]
        if hits:
            self.section(_("Im Store"), hits)
        if len(text) >= 3:
            known = {a["ref"] for a in self.apps}
            lines = []
            ft.Task(["flatpak", "search", "--columns=application,name,description", text],
                    on_line=lines.append,
                    on_done=lambda _s: self.show_flathub(text, lines, known))
        elif not hits:
            self.body.append(Adw.StatusPage(icon_name="system-search-symbolic", title=_("Nichts gefunden")))

    def show_flathub(self, text, lines, known):
        if self.search.get_text().strip().lower() != text:
            return  # Suche hat sich inzwischen geändert
        extra = []
        for line in lines:
            parts = line.split("\t")
            if len(parts) >= 2 and "." in parts[0] and parts[0] not in known:
                extra.append({"id": "fh:" + parts[0], "name": parts[1], "summary": (parts[2:] or [""])[0],
                              "icon": parts[0], "source": "flatpak", "ref": parts[0]})
        if extra:
            self.section(_("Weitere Apps von Flathub"), extra[:30])
        elif not self.cards:
            self.body.append(Adw.StatusPage(icon_name="system-search-symbolic", title=_("Nichts gefunden"),
                                            description=_("Versuch einen anderen Suchbegriff.")))


class StoreApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id="org.frametide.Store", flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        ft.load_css()
        (self.props.active_window or StoreWindow(self)).present()


if __name__ == "__main__":
    sys.exit(StoreApp().run(sys.argv))
