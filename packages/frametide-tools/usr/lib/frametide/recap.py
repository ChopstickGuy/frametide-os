#!/usr/bin/python3
"""Frametide – Jahresrückblick: dein Jahr als Story-Karten zum Durchwischen.

  frametide-recap               Rückblick anzeigen (Januar: letztes Jahr, sonst laufendes)
  frametide-recap --year 2026   bestimmtes Jahr
  frametide-recap --if-due      einmal pro Jahr im Dezember/Anfang Januar (Autostart)

Alle Zahlen werden lokal berechnet (recap_data.py); nichts wird hochgeladen.
"""
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import frametide_common as ft  # noqa: E402
from frametide_common import Adw, Gio, GLib, Gtk, _  # noqa: E402
from frametide_common import INDIGO, TEAL, VIOLET, rgb  # noqa: E402
from frametide_i18n import LANG  # noqa: E402

import gi  # noqa: E402

gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Pango, PangoCairo  # noqa: E402

import recap_data  # noqa: E402

SEEN = os.path.join(GLib.get_user_config_dir(), "frametide", "recap-seen")
INK = (0xF3, 0xF6, 0xFD)
MUTE = (0xC9, 0xD1, 0xE3)
WIDTH, HEIGHT = 400, 712  # 9:16
PAD = 30

CSS = """
.rc-root { background-color: #07080D; }
.rc-kicker { color: #22D3EE; font-weight: 800; font-size: 12px; letter-spacing: 2.4px; }
.rc-kicker.violet { color: #C084FC; }
.rc-big { color: #F3F6FD; font-size: 34px; font-weight: 800; letter-spacing: -0.6px; }
.rc-sub { color: alpha(#C9D1E3, .84); font-size: 15px; }
.rc-brand { color: alpha(#F3F6FD, .9); font-weight: 700; font-size: 14px; }
.rc-pill { color: #F3F6FD; font-weight: 650; font-size: 13px; padding: 7px 14px; border-radius: 999px;
           background-color: alpha(white, .09); border: 1px solid alpha(white, .12); }
.rc-tile { padding: 12px 14px; border-radius: 16px; background-color: alpha(white, .06);
           border: 1px solid alpha(white, .08); }
.rc-tile-label { color: alpha(#C9D1E3, .8); font-size: 12px; }
.rc-game { color: #F3F6FD; font-weight: 700; font-size: 16px; }
.rc-game-sub { color: alpha(#C9D1E3, .78); font-size: 13px; }
.rc-rank { color: alpha(#F3F6FD, .35); font-weight: 850; font-size: 30px; }
.rc-month { color: alpha(#C9D1E3, .7); font-size: 10px; }
.rc-share { background-image: linear-gradient(100deg, #22D3EE, #6D7CFF 60%, #A855F7); color: #0A0D18;
            font-weight: 800; font-size: 16px; border-radius: 16px; min-height: 50px; border: none;
            box-shadow: none; }
.rc-share:hover { filter: brightness(1.08); }
.rc-note { color: alpha(#C9D1E3, .62); font-size: 11px; }
.rc-emblem-icon { color: #FFFFFF; }
"""

# Farbwelt je Karte: Verlauf oben → unten, Lichtschein (Farbe, Deckkraft, x, y), Wellenfarben, Wellenhöhe
THEMES = {
    "intro": ((0x05, 0x07, 0x0F), (0x1A, 0x16, 0x3A), (VIOLET, .35, .85, .10), (INDIGO, TEAL, VIOLET, TEAL), .27),
    "games": ((0x04, 0x12, 0x19), (0x0E, 0x18, 0x38), (TEAL, .30, .15, .08), (TEAL, INDIGO, TEAL, INDIGO), .22),
    "top": ((0x0A, 0x0B, 0x1E), (0x17, 0x15, 0x42), (INDIGO, .32, .80, .00), (INDIGO, VIOLET, INDIGO, VIOLET), .18),
    "night": ((0x06, 0x04, 0x0F), (0x22, 0x10, 0x3F), (VIOLET, .40, .75, .12), (VIOLET, INDIGO, VIOLET, INDIGO), .17),
    "dev": ((0x03, 0x11, 0x0F), (0x0B, 0x1E, 0x2E), (TEAL, .30, .20, .10), (TEAL, (0x34, 0xD3, 0x99), TEAL, INDIGO), .18),
    "type": ((0x0B, 0x08, 0x20), (0x0A, 0x1A, 0x2E), (INDIGO, .45, .50, .30), (TEAL, INDIGO, VIOLET, INDIGO), .17),
}
WAVE_LAYERS = ((.30, 10, 340, 0.0, .22), (.48, 13, 260, 1.7, .32), (.64, 9, 200, 3.1, .48), (.80, 7, 150, 4.4, .90))

MONTHS = [_("Januar"), _("Februar"), _("März"), _("April"), _("Mai"), _("Juni"), _("Juli"), _("August"),
          _("September"), _("Oktober"), _("November"), _("Dezember")]
WEEKDAYS = [_("Montag"), _("Dienstag"), _("Mittwoch"), _("Donnerstag"), _("Freitag"), _("Samstag"), _("Sonntag")]

TYPES = {
    "night_owl": ("weather-clear-night-symbolic", _("Die Nachteule"),
                  _("{value} % deiner Zeit am PC lagen zwischen 22 und 4 Uhr. Der Mond ist dein festes Teammitglied.")),
    "early_bird": ("weather-clear-symbolic", _("Der Frühaufsteher"),
                   _("{value} % deiner Zeit am PC lagen vor 9 Uhr. Erst Kaffee, dann GG.")),
    "coder": ("utilities-terminal-symbolic", _("Der Code-Magier"),
              _("{value} Commits in einem Jahr. Deine Tastatur hätte gern Urlaub.")),
    "marathon": ("input-gaming-symbolic", _("Der Marathon-Zocker"),
                 _("{value} Stunden gezockt. Ausdauer: legendär.")),
    "loyal": ("emblem-favorite-symbolic", _("Die treue Seele"),
              _("Du und {value} – eine Beziehung, die hält.")),
    "weekend": ("x-office-calendar-symbolic", _("Der Wochenend-Krieger"),
                _("{value} % deiner Zeit am PC fielen aufs Wochenende. Montag ist nur ein Gerücht.")),
    "collector": ("view-grid-symbolic", _("Der Sammler"),
                  _("{value} neue Apps und Spiele. Dein Verlauf ist ein kleines Museum.")),
    "allrounder": ("starred-symbolic", _("Der Allrounder"),
                   _("Ein bisschen von allem – genau die richtige Mischung.")),
}


# ------------------------------------------------------------------ Formate

def num(n):
    text = f"{int(n):,}"
    return text.replace(",", ".") if LANG[:2] in ("de", "es", "it", "pt") else text


def hours_text(minutes):
    if minutes < 60:
        return _("{n} Minuten").format(n=num(minutes))
    h = round(minutes / 60)
    return _("1 Stunde") if h == 1 else _("{n} Stunden").format(n=num(h))


def date_text(iso):
    tm = time.strptime(iso, "%Y-%m-%d")
    return _("{day}. {month}").format(day=tm.tm_mday, month=MONTHS[tm.tm_mon - 1])


def clock_text(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


def font_family():
    name = Gtk.Settings.get_default().props.gtk_font_name or "Sans 11"
    return Pango.FontDescription.from_string(name).get_family() or "Sans"


def ease_out(p):
    return 1 - (1 - max(0.0, min(1.0, p))) ** 3


# ---------------------------------------------------------- Zeichnen (cairo)

def brand_gradient(x0, y0, x1, y1):
    import cairo
    grad = cairo.LinearGradient(x0, y0, x1, y1)
    grad.add_color_stop_rgb(0, *rgb(TEAL)[:3])
    grad.add_color_stop_rgb(.55, *rgb(INDIGO)[:3])
    grad.add_color_stop_rgb(1, *rgb(VIOLET)[:3])
    return grad


def paint_background(cr, w, h, theme, t=0.0, seed=0.0):
    """Kartenhintergrund: Verlauf, Lichtschein und Frametide-Wellen am unteren Rand."""
    import cairo
    top, bottom, (glow, glow_a, gx, gy), colors, wave = THEMES[theme]
    bg = cairo.LinearGradient(0, 0, w * .35, h)
    bg.add_color_stop_rgb(0, *rgb(top)[:3])
    bg.add_color_stop_rgb(1, *rgb(bottom)[:3])
    cr.set_source(bg)
    cr.paint()
    radius = max(w, h) * .6
    light = cairo.RadialGradient(w * gx, h * gy, 0, w * gx, h * gy, radius)
    light.add_color_stop_rgba(0, *rgb(glow, glow_a))
    light.add_color_stop_rgba(1, *rgb(glow, 0))
    cr.set_source(light)
    cr.paint()
    k = w / 360
    area = h * wave
    for i, (base, amp, length, phase, alpha) in enumerate(WAVE_LAYERS):
        y0 = h - area + area * base
        speed = (.35, -.28, .45, -.6)[i]
        cr.new_path()
        cr.move_to(0, h)
        x = 0.0
        while x <= w + 6 * k:
            arg = 2 * math.pi * x / (length * k)
            y = (y0 + amp * k * math.sin(arg + phase + seed + t * speed)
                 + amp * k * .35 * math.sin(arg / .47 - seed * 1.3 - t * speed * 1.3))
            cr.line_to(x, y)
            x += 6 * k
        cr.line_to(w, h)
        cr.close_path()
        cr.set_source_rgba(*rgb(colors[i % len(colors)], alpha))
        cr.fill()


def rounded_rect(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def make_layout(layout, text, size, weight=Pango.Weight.ULTRABOLD, spacing=0.0, width=None):
    desc = Pango.FontDescription.from_string(font_family())
    desc.set_absolute_size(size * Pango.SCALE)
    desc.set_weight(weight)
    layout.set_font_description(desc)
    if width:
        layout.set_width(int(width * Pango.SCALE))
        layout.set_ellipsize(Pango.EllipsizeMode.END)
    escaped = GLib.markup_escape_text(text)
    layout.set_markup(f'<span letter_spacing="{int(spacing * size * 1024)}">{escaped}</span>' if spacing else escaped,
                      -1)
    return layout


def draw_text(cr, text, x, y, size, weight=Pango.Weight.BOLD, color=INK, alpha=1.0, align=0.0, spacing=0.0,
              gradient=False, width=None):
    """Text mit PangoCairo; align 0/.5/1 = links/Mitte/rechts von x. Gibt die Höhe zurück."""
    layout = make_layout(PangoCairo.create_layout(cr), text, size, weight, spacing, width)
    _ink, logical = layout.get_pixel_extents()
    x0 = x - logical.width * align
    cr.move_to(x0, y)
    if gradient:
        PangoCairo.layout_path(cr, layout)
        cr.set_source(brand_gradient(x0, y + logical.height, x0 + logical.width, y))
        cr.fill()
    else:
        cr.set_source_rgba(*rgb(color, alpha))
        PangoCairo.show_layout(cr, layout)
    return logical.height


# --------------------------------------------------------------- Bausteine

class CardBackground(Gtk.DrawingArea):
    def __init__(self, theme, seed):
        super().__init__(hexpand=True, vexpand=True)
        self.theme, self.seed, self.t, self.tick = theme, seed, 0.0, None
        self.set_draw_func(lambda _a, cr, w, h: paint_background(cr, w, h, self.theme, self.t, self.seed))

    def set_running(self, running):
        if running and self.tick is None:
            self.tick = self.add_tick_callback(self._tick)
        elif not running and self.tick is not None:
            self.remove_tick_callback(self.tick)
            self.tick = None

    def _tick(self, _widget, clock):
        self.t = clock.get_frame_time() / 1_000_000
        self.queue_draw()
        return True


class GradientText(Gtk.DrawingArea):
    """Große Zahl/Überschrift im Frametide-Verlauf; passt sich an die verfügbare Breite an."""

    def __init__(self, text, size, max_width=WIDTH - 2 * PAD, align=0.0, weight=Pango.Weight.HEAVY):
        super().__init__()
        self.text, self.align, self.weight = text, align, weight
        self.size = size
        width = self._layout(text).get_pixel_extents()[1].width
        if width > max_width:
            self.size = size * max_width / width
        _ink, logical = self._layout(text).get_pixel_extents()
        self.set_content_width(min(max_width, logical.width + 4))
        self.set_content_height(logical.height)
        self.set_halign(Gtk.Align.CENTER if align == .5 else Gtk.Align.START)
        self.set_draw_func(self._draw)

    def _layout(self, text):
        return make_layout(self.create_pango_layout(""), text, self.size, self.weight, spacing=-.045)

    def set_text(self, text):
        self.text = text
        self.queue_draw()

    def _draw(self, _area, cr, w, _h):
        layout = self._layout(self.text)
        _ink, logical = layout.get_pixel_extents()
        x = (w - logical.width) * self.align
        cr.move_to(x, 0)
        PangoCairo.layout_path(cr, layout)
        cr.set_source(brand_gradient(x, logical.height, x + logical.width, 0))
        cr.fill()

    def count_up(self, target, fmt=num, duration=1400):
        """Zahl zählt beim Erscheinen hoch."""
        self.set_text(fmt(0))
        animate(self, duration, lambda p: self.set_text(fmt(round(target * ease_out(p)))))


def animate(widget, duration, callback, delay=0):
    def start():
        anim = Adw.TimedAnimation(widget=widget, value_from=0, value_to=1, duration=duration,
                                  target=Adw.CallbackAnimationTarget.new(callback))
        anim.set_easing(Adw.Easing.LINEAR)
        widget._rc_anim = anim  # Referenz halten, sonst räumt Python die Animation weg
        anim.play()
        return False
    if delay:
        GLib.timeout_add(delay, start)
    else:
        start()


class BarChart(Gtk.DrawingArea):
    """Monatsbalken, die nacheinander hochwachsen; der stärkste Monat leuchtet."""

    def __init__(self, values):
        super().__init__(content_height=96, hexpand=True)
        self.values, self.p = values, 0.0
        self.peak = max(range(len(values)), key=lambda i: values[i])
        self.set_draw_func(self._draw)

    def play(self):
        animate(self, 1300, self._set)

    def _set(self, p):
        self.p = p
        self.queue_draw()

    def _draw(self, _area, cr, w, h):
        import cairo
        n, gap = len(self.values), 6
        bw = (w - gap * (n - 1)) / n
        top = max(self.values) or 1
        for i, v in enumerate(self.values):
            grow = ease_out(self.p * 1.6 - i * .05)
            bh = max(4, h * v / top * grow)
            x, y = i * (bw + gap), h - bh
            grad = cairo.LinearGradient(0, y, 0, h)
            if i == self.peak:
                grad.add_color_stop_rgb(0, 1, 1, 1)
                grad.add_color_stop_rgb(1, *rgb(TEAL)[:3])
            else:
                grad.add_color_stop_rgba(0, *rgb(TEAL))
                grad.add_color_stop_rgba(1, *rgb(INDIGO, .5))
            rounded_rect(cr, x, y, bw, bh, min(6, bw / 2, bh / 2))
            cr.set_source(grad)
            cr.fill()


class Meter(Gtk.DrawingArea):
    def __init__(self, fraction):
        super().__init__(content_height=4, hexpand=True, margin_top=6)
        self.fraction, self.p = fraction, 0.0
        self.set_draw_func(self._draw)

    def play(self, delay=0):
        animate(self, 900, self._set, delay)

    def _set(self, p):
        self.p = p
        self.queue_draw()

    def _draw(self, _area, cr, w, h):
        import cairo
        rounded_rect(cr, 0, 0, w, h, h / 2)
        cr.set_source_rgba(1, 1, 1, .1)
        cr.fill()
        fill = w * self.fraction * ease_out(self.p)
        if fill > 1:
            grad = cairo.LinearGradient(0, 0, fill, 0)
            grad.add_color_stop_rgb(0, *rgb(INDIGO)[:3])
            grad.add_color_stop_rgb(1, *rgb(VIOLET)[:3])
            rounded_rect(cr, 0, 0, fill, h, h / 2)
            cr.set_source(grad)
            cr.fill()


TILE_COLORS = ((TEAL, INDIGO), (INDIGO, VIOLET), (VIOLET, (0xEC, 0x48, 0x99)), (TEAL, (0x3B, 0x82, 0xF6)),
               ((0x34, 0xD3, 0x99), TEAL))


class GameTile(Gtk.DrawingArea):
    """Farbige Kachel mit Kürzel statt Cover-Bild."""

    def __init__(self, name, index):
        super().__init__(content_width=46, content_height=46, valign=Gtk.Align.CENTER)
        words = [w for w in name.replace(":", " ").split() if w[:1].isalnum()]
        self.initials = ("".join(w[0] for w in words[:2]) if len(words) > 1 else name[:2]).upper()
        self.colors = TILE_COLORS[index % len(TILE_COLORS)]
        self.set_draw_func(self._draw)

    def _draw(self, _area, cr, w, h):
        import cairo
        grad = cairo.LinearGradient(0, 0, w, h)
        grad.add_color_stop_rgb(0, *rgb(self.colors[0])[:3])
        grad.add_color_stop_rgb(1, *rgb(self.colors[1])[:3])
        rounded_rect(cr, 0, 0, w, h, 12)
        cr.set_source(grad)
        cr.fill()
        layout = make_layout(PangoCairo.create_layout(cr), self.initials, 15, Pango.Weight.ULTRABOLD)
        _ink, logical = layout.get_pixel_extents()
        cr.move_to((w - logical.width) / 2, (h - logical.height) / 2)
        cr.set_source_rgb(1, 1, 1)
        PangoCairo.show_layout(cr, layout)


class TypeEmblem(Gtk.Overlay):
    """Leuchtender Kreis im Markenverlauf mit dem Symbol des Spielertyps."""

    def __init__(self, icon):
        super().__init__(halign=Gtk.Align.CENTER, margin_top=10)
        area = Gtk.DrawingArea(content_width=150, content_height=150)
        self.p = 0.0
        area.set_draw_func(self._draw)
        self.area = area
        self.set_child(area)
        self.icon = Gtk.Image(icon_name=icon, pixel_size=62, css_classes=["rc-emblem-icon"],
                              halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, opacity=0)
        self.add_overlay(self.icon)

    def play(self):
        def step(p):
            self.p = p
            self.icon.set_opacity(ease_out(p))
            self.area.queue_draw()
        animate(self.area, 900, step)

    def _draw(self, _area, cr, w, h):
        import cairo
        s = .6 + .4 * ease_out(self.p)
        cx, cy, r = w / 2, h / 2, 48 * s
        glow = cairo.RadialGradient(cx, cy, r * .6, cx, cy, r * 1.55)
        glow.add_color_stop_rgba(0, *rgb(INDIGO, .55))
        glow.add_color_stop_rgba(1, *rgb(VIOLET, 0))
        cr.set_source(glow)
        cr.paint()
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.set_source(brand_gradient(cx - r, cy + r, cx + r, cy - r))
        cr.fill()


class StoryProgress(Gtk.DrawingArea):
    """Segmentleiste oben wie bei Stories; folgt dem Wischen fließend."""

    def __init__(self, count):
        super().__init__(content_height=3, hexpand=True, valign=Gtk.Align.START,
                         margin_top=16, margin_start=18, margin_end=18)
        self.count, self.position = count, 0.0
        self.set_draw_func(self._draw)

    def set_position(self, position):
        self.position = position
        self.queue_draw()

    def _draw(self, _area, cr, w, h):
        gap = 5
        seg = (w - gap * (self.count - 1)) / self.count
        for i in range(self.count):
            x = i * (seg + gap)
            rounded_rect(cr, x, 0, seg, h, h / 2)
            cr.set_source_rgba(1, 1, 1, .22)
            cr.fill()
            fill = seg * max(0.0, min(1.0, self.position - i + 1))
            if fill > 0:
                rounded_rect(cr, x, 0, fill, h, h / 2)
                cr.set_source_rgba(1, 1, 1, .95)
                cr.fill()


def label(text, css, xalign=0.0, wrap=True, markup=False, **kwargs):
    lbl = Gtk.Label(xalign=xalign, wrap=wrap, css_classes=css if isinstance(css, list) else [css],
                    max_width_chars=34, **kwargs)
    lbl.set_markup(text) if markup else lbl.set_text(text)
    lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    return lbl


def bold(text):
    return f'<b><span foreground="#F3F6FD">{GLib.markup_escape_text(str(text))}</span></b>'


def spacer(height=0, expand=False):
    return Gtk.Box(height_request=height, vexpand=expand)


class Card(Gtk.Overlay):
    def __init__(self, theme, seed=0.0):
        super().__init__(hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.bg = CardBackground(theme, seed)
        self.set_child(self.bg)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=50, margin_bottom=26,
                           margin_start=PAD, margin_end=PAD)
        self.add_overlay(self.box)
        self.on_enter, self.played = [], False

    def add(self, widget):
        self.box.append(widget)
        return widget

    def enter(self):
        if not self.played:
            self.played = True
            for callback in self.on_enter:
                callback()


# ------------------------------------------------------------------ Karten

def intro_card(s):
    card = Card("intro", .4)
    brand = Gtk.Box(spacing=8)
    brand.append(Gtk.Image(icon_name="frametide-logo", pixel_size=22))
    brand.append(label("Frametide OS", "rc-brand", wrap=False))
    card.add(brand)
    card.add(spacer(70))
    card.add(label(_("DEIN JAHRESRÜCKBLICK"), "rc-kicker"))
    year = card.add(GradientText(str(s["year"]), 128))
    year.set_margin_top(10)
    hello = _("Was für ein Jahr, {name}.").format(name=s["name"]) if s["name"] else _("Was für ein Jahr.")
    card.add(label(hello, "rc-big", margin_top=14))
    sub = _("Wir haben nachgezählt – ganz privat, direkt auf deinem PC.")
    if s["days_with_frametide"]:
        sub += "\n" + _("Seit {n} Tagen mit Frametide unterwegs.").format(n=num(s["days_with_frametide"]))
    card.add(label(sub, "rc-sub", margin_top=12))
    card.add(spacer(expand=True))
    card.add(label(_("Tippen oder wischen →"), "rc-pill", wrap=False, halign=Gtk.Align.START))
    card.add(spacer(118))
    return card


def games_card(s):
    card = Card("games", 2.0)
    minutes = s["game_minutes"]
    hours = round(minutes / 60)
    card.add(label(_("GEZOCKT"), "rc-kicker"))
    big = card.add(GradientText(num(hours), 132))
    big.set_margin_top(18)
    card.on_enter.append(lambda: big.count_up(hours))
    card.add(label(_("Stunde") if hours == 1 else _("Stunden"), "rc-big"))
    if s["games_source"] == "steam":
        sub = _("Gesamtspielzeit deiner Steam-Spiele, die du {year} gespielt hast.").format(year=s["year"])
    else:
        days = minutes / 60 / 24
        sub = _("Das sind {days} Tage am Stück.").format(days=bold(num(round(days)))) if days >= 1.5 else ""
        joke = (_("Ein entspanntes Jahr – Gras anfassen zählt auch.") if hours < 50 else
                _("Genug für ein paar richtig gute Abende.") if hours < 200 else
                _("Deine Couch kennt inzwischen deine Form.") if hours < 500 else
                _("Dein Stuhl will langsam Miete von dir."))
        sub = f"{sub}\n{GLib.markup_escape_text(joke)}" if sub else GLib.markup_escape_text(joke)
    card.add(label(sub if s["games_source"] != "steam" else GLib.markup_escape_text(sub), "rc-sub",
                   markup=True, margin_top=12))
    card.add(spacer(expand=True))
    if s["months"]:
        chart = card.add(BarChart(s["months"]))
        card.on_enter.append(lambda: GLib.timeout_add(250, lambda: chart.play() or False))
        row = Gtk.Box(homogeneous=True, spacing=6, margin_top=6)
        for name in MONTHS:
            row.append(label(name[:1].upper(), "rc-month", xalign=.5, wrap=False))
        card.add(row)
        best = max(range(12), key=lambda i: s["months"][i])
        card.add(label(_("Dein stärkster Monat: {month} mit {hours}").format(
            month=f'<b><span foreground="#22D3EE">{MONTHS[best]}</span></b>',
            hours=hours_text(s["months"][best])), "rc-sub", markup=True, margin_top=10))
    else:
        card.add(label(_("Ab jetzt zählt Frametide selbst mit – nächstes Jahr mit Monaten und allen Launchern."),
                       "rc-note"))
    card.add(spacer(84))
    return card


def top_card(s):
    card = Card("top", 3.3)
    top = s["games"]
    card.add(label(_("DEINE TOP {n}").format(n=len(top)), "rc-kicker"))
    card.add(label(_("Du hattest"), "rc-big", margin_top=12))
    card.add(GradientText(_("Lieblinge."), 34))
    card.add(spacer(14))
    most = top[0]["minutes"] or 1
    for i, game in enumerate(top):
        row = Gtk.Box(spacing=14, margin_top=7, margin_bottom=7)
        rank = GradientText("1", 30) if i == 0 else label(str(i + 1), "rc-rank", wrap=False)
        rank.set_size_request(30, -1)
        rank.set_valign(Gtk.Align.CENTER)
        row.append(rank)
        row.append(GameTile(game["name"], i))
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        name = label(game["name"], "rc-game", wrap=False)
        name.set_ellipsize(Pango.EllipsizeMode.END)
        col.append(name)
        col.append(label(hours_text(game["minutes"]), "rc-game-sub", wrap=False))
        meter = Meter(game["minutes"] / most)
        col.append(meter)
        row.append(col)
        rev = Gtk.Revealer(child=row, transition_type=Gtk.RevealerTransitionType.SLIDE_UP, transition_duration=320)
        card.add(rev)

        def show(rev=rev, meter=meter, i=i):
            GLib.timeout_add(120 + i * 140, lambda: rev.set_reveal_child(True) or meter.play(200) or False)
        card.on_enter.append(show)
    card.add(spacer(expand=True))
    return card


def facts_card(s):
    card = Card("night", 5.1)
    night = s["night"]
    if night:
        card.add(label(_("LÄNGSTE NACHT"), ["rc-kicker", "violet"]))
        card.add(GradientText(clock_text(night["minute"]), 104)).set_margin_top(16)
        text = _("Am {date} um {time} Uhr warst du noch am PC.").format(
            date=bold(date_text(night["date"])), time=bold(clock_text(night["minute"])))
        card.add(label(text + "\n" + GLib.markup_escape_text(_("Nur noch eine Runde, oder?")), "rc-sub",
                       markup=True, margin_top=12))
    else:
        card.add(label(_("DEIN JAHR IN ZAHLEN"), ["rc-kicker", "violet"]))
        card.add(label(_("Was dein PC so erlebt hat."), "rc-big", margin_top=12))
    card.add(spacer(24))
    tiles = [(s["pc_minutes"] and round(s["pc_minutes"] / 60), _("Stunden PC an")),
             (s["boots"], _("Mal hochgefahren")),
             (s["apps_installed"], _("neue Apps")),
             (s["screenshots"], _("Screenshots"))]
    tiles = [(v, t) for v, t in tiles if v]
    grid = Gtk.Grid(column_spacing=10, row_spacing=10, column_homogeneous=True)
    for i, (value, text) in enumerate(tiles[:4]):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["rc-tile"])
        number = GradientText(num(value), 28, max_width=(WIDTH - 2 * PAD - 10) / 2 - 30)
        box.append(number)
        box.append(label(text, "rc-tile-label"))
        grid.attach(box, i % 2, i // 2, 1, 1)
        card.on_enter.append(lambda n=number, v=value, i=i: GLib.timeout_add(
            150 + i * 120, lambda: n.count_up(v, duration=1100) or False))
    card.add(grid)
    if s["weekday"] is not None:
        day = Gtk.Box(css_classes=["rc-tile"], margin_top=10)
        day.append(label(_("Lieblingstag am PC"), "rc-tile-label", hexpand=True, valign=Gtk.Align.CENTER))
        day.append(GradientText(WEEKDAYS[s["weekday"]], 20))
        card.add(day)
    card.add(spacer(expand=True))
    return card


def dev_card(s):
    card = Card("dev", 4.2)
    card.add(label(_("CODE"), "rc-kicker"))
    big = card.add(GradientText(num(s["commits"]), 132))
    big.set_margin_top(18)
    card.on_enter.append(lambda: big.count_up(s["commits"]))
    card.add(label(_("Commits"), "rc-big"))
    text = (_("Am fleißigsten warst du in {repo}.").format(repo=bold(s["top_repo"])) + "\n"
            if s["top_repo"] else "")
    card.add(label(text + GLib.markup_escape_text(_("Git blame zeigt diesmal auf dich – im besten Sinne.")),
                   "rc-sub", markup=True, margin_top=12))
    card.add(spacer(expand=True))
    return card


def type_card(s, on_share):
    card = Card("type", 6.6)
    kind = s["type"]["id"]
    icon, title, text = TYPES.get(kind, TYPES["allrounder"])
    value = s["type"]["value"]
    card.add(label(_("DEIN TYP"), "rc-kicker", xalign=.5))
    emblem = card.add(TypeEmblem(icon))
    card.on_enter.append(emblem.play)
    name = card.add(GradientText(title, 40, align=.5))
    name.set_margin_top(8)
    card.add(label(text.format(value=num(value) if isinstance(value, (int, float)) else value), "rc-sub",
                   xalign=.5, justify=Gtk.Justification.CENTER, margin_top=10))
    card.add(spacer(expand=True))
    share = Gtk.Button(css_classes=["rc-share"])
    inner = Gtk.Box(spacing=9, halign=Gtk.Align.CENTER)
    inner.append(Gtk.Image(icon_name="emblem-shared-symbolic"))
    inner.append(Gtk.Label(label=_("Als Bild teilen")))
    share.set_child(inner)
    share.connect("clicked", on_share)
    card.add(share)
    card.add(label(_("Ausgewertet nur auf deinem PC – nichts wird hochgeladen."), "rc-note", xalign=.5,
                   justify=Gtk.Justification.CENTER, margin_top=10))
    card.add(spacer(78))
    return card


def build_cards(s, on_share):
    cards = [intro_card(s)]
    if s["game_minutes"] >= 60:
        cards.append(games_card(s))
    if len(s["games"]) >= 2:
        cards.append(top_card(s))
    if s["night"] or s["pc_minutes"] or s["apps_installed"] or s["screenshots"]:
        cards.append(facts_card(s))
    if s["commits"] >= 10:
        cards.append(dev_card(s))
    cards.append(type_card(s, on_share))
    return cards


# ------------------------------------------------------------ Teilen-Bild

def render_share(s, path):
    """Zusammenfassung als 1080×1920-Bild (Story-Format für Discord, Instagram & Co.)."""
    import cairo
    w, h, m = 1080, 1920, 96
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(surface)
    paint_background(cr, w, h, "type", seed=6.6)
    y = 130
    draw_text(cr, f"FRAMETIDE OS · {s['year']}", m, y, 34, Pango.Weight.ULTRABOLD, TEAL, spacing=.16)
    y += 70
    y += draw_text(cr, _("Mein Jahr mit Frametide"), m, y, 72, Pango.Weight.ULTRABOLD, width=w - 2 * m)
    y += 40
    if s["game_minutes"] >= 60:
        value, caption = round(s["game_minutes"] / 60), _("Stunden gezockt")
    else:
        value, caption = round((s["pc_minutes"] or 0) / 60), _("Stunden am PC")
    y += draw_text(cr, num(value), m - 8, y, 300, Pango.Weight.HEAVY, gradient=True, spacing=-.045) - 40
    y += draw_text(cr, caption, m, y, 58, Pango.Weight.ULTRABOLD) + 60
    if s["games"]:
        draw_text(cr, _("TOP-SPIELE"), m, y, 30, Pango.Weight.ULTRABOLD, TEAL, spacing=.16)
        y += 64
        for i, game in enumerate(s["games"][:5]):
            draw_text(cr, str(i + 1), m, y, 52, Pango.Weight.HEAVY, INK, alpha=.35, gradient=(i == 0))
            draw_text(cr, game["name"], m + 90, y + 2, 44, Pango.Weight.BOLD, width=w - 2 * m - 90 - 260)
            draw_text(cr, hours_text(game["minutes"]), w - m, y + 8, 36, Pango.Weight.MEDIUM, MUTE, align=1)
            y += 84
        y += 30
    chips = []
    if s["night"]:
        chips.append((clock_text(s["night"]["minute"]), _("längste Nacht")))
    if s["weekday"] is not None:
        chips.append((WEEKDAYS[s["weekday"]], _("Lieblingstag")))
    if s["commits"] >= 10:
        chips.append((num(s["commits"]), _("Commits")))
    if s["apps_installed"]:
        chips.append((num(s["apps_installed"]), _("neue Apps")))
    chips = chips[:3]
    if chips:
        cw = (w - 2 * m - 24 * (len(chips) - 1)) / len(chips)
        for i, (big, small) in enumerate(chips):
            x = m + i * (cw + 24)
            rounded_rect(cr, x, y, cw, 170, 36)
            cr.set_source_rgba(1, 1, 1, .07)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, .1)
            cr.set_line_width(2)
            cr.stroke()
            draw_text(cr, big, x + 34, y + 30, 56, Pango.Weight.HEAVY, gradient=True, width=cw - 60)
            draw_text(cr, small, x + 34, y + 108, 30, Pango.Weight.MEDIUM, MUTE, width=cw - 60)
        y += 230
    kind = s["type"]["id"]
    draw_text(cr, _("DEIN TYP"), m, y, 30, Pango.Weight.ULTRABOLD, TEAL, spacing=.16)
    draw_text(cr, TYPES.get(kind, TYPES["allrounder"])[1], m - 4, y + 44, 104, Pango.Weight.HEAVY,
              gradient=True, spacing=-.03, width=w - 2 * m)
    draw_text(cr, "Frametide OS", w / 2, h - 110, 34, Pango.Weight.BOLD, INK, alpha=.9, align=.5)
    surface.write_to_png(path)


def share_path(year):
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES) or os.path.expanduser("~")
    os.makedirs(pictures, exist_ok=True)
    return os.path.join(pictures, f"Frametide-Recap-{year}.png")


# ------------------------------------------------------------------ Fenster

class RecapWindow(Adw.ApplicationWindow):
    def __init__(self, app, stats=None, year=None):
        super().__init__(application=app, title=_("Jahresrückblick"), default_width=WIDTH,
                         default_height=HEIGHT, resizable=False, css_classes=["rc-root"])
        self.year, self.stats, self.cards = year, None, []
        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        if stats:
            self.show_stats(stats)
        else:
            self.show_loading()
            ft.in_thread(lambda: recap_data.build(year), self.show_stats)

    def show_loading(self):
        card = Card("intro", .4)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, vexpand=True, valign=Gtk.Align.CENTER)
        box.append(ft.WaveSpinner(56))
        box.append(label(_("Dein Jahr wird ausgewertet …"), "rc-sub", xalign=.5))
        card.add(box)
        card.bg.set_running(True)
        self.toasts.set_child(card)

    def show_stats(self, stats):
        if isinstance(stats, Exception):
            stats = None
        if not stats:
            self.toasts.set_child(Adw.StatusPage(icon_name="dialog-warning-symbolic",
                                                 title=_("Rückblick nicht verfügbar"),
                                                 description=_("Die Daten konnten nicht gelesen werden.")))
            return False
        self.stats = stats
        self.cards = build_cards(stats, self.on_share)
        self.carousel = Adw.Carousel(allow_mouse_drag=True, allow_scroll_wheel=True, hexpand=True, vexpand=True)
        for card in self.cards:
            self.carousel.append(card)
        self.carousel.connect("page-changed", self.on_page)
        self.progress = StoryProgress(len(self.cards))
        self.carousel.connect("notify::position", lambda c, _p: self.progress.set_position(c.get_position()))
        click = Gtk.GestureClick()
        click.connect("released", self.on_click)
        self.carousel.add_controller(click)

        overlay = Gtk.Overlay(child=self.carousel)
        handle = Gtk.WindowHandle(child=self.progress, valign=Gtk.Align.START, height_request=40)
        overlay.add_overlay(handle)
        close = Gtk.Button(icon_name="window-close-symbolic", css_classes=["circular", "osd"],
                           halign=Gtk.Align.END, valign=Gtk.Align.START, margin_top=30, margin_end=14,
                           tooltip_text=_("Schließen"), focusable=False)
        close.connect("clicked", lambda _b: self.close())
        overlay.add_overlay(close)
        self.toasts.set_child(overlay)
        self.on_page(self.carousel, 0)
        return False

    def on_page(self, _carousel, index):
        for i, card in enumerate(self.cards):
            card.bg.set_running(i == index)
        self.cards[index].enter()

    def go(self, step):
        index = round(self.carousel.get_position()) + step
        if 0 <= index < len(self.cards):
            self.carousel.scroll_to(self.cards[index], True)

    def on_click(self, gesture, _n, x, y):
        widget = self.carousel.pick(x, y, Gtk.PickFlags.DEFAULT)
        while widget is not None and widget is not self.carousel:
            if isinstance(widget, Gtk.Button):
                return
            widget = widget.get_parent()
        self.go(-1 if x < self.carousel.get_width() * .3 else 1)

    def on_key(self, _ctrl, keyval, _code, _state):
        if keyval in (Gdk.KEY_Right, Gdk.KEY_space, Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.go(1)
        elif keyval == Gdk.KEY_Left:
            self.go(-1)
        elif keyval == Gdk.KEY_Escape:
            self.close()
        else:
            return False
        return True

    def on_share(self, _button):
        path = share_path(self.stats["year"])
        try:
            render_share(self.stats, path)
            self.get_clipboard().set_texture(Gdk.Texture.new_from_filename(path))
        except Exception as e:  # noqa: BLE001 – Fehler als Hinweis zeigen
            self.toasts.add_toast(Adw.Toast(title=_("Bild konnte nicht erstellt werden: {error}").format(error=e)))
            return
        toast = Adw.Toast(title=_("Bild gespeichert und in die Zwischenablage kopiert"), button_label=_("Öffnen"),
                          timeout=6)
        toast.connect("button-clicked",
                      lambda _t: Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(path).get_uri(), None))
        self.toasts.add_toast(toast)


def mark_seen(year):
    os.makedirs(os.path.dirname(SEEN), exist_ok=True)
    seen = set(recap_data._read(SEEN).split())
    seen.add(str(year))
    with open(SEEN, "w") as f:
        f.write("\n".join(sorted(seen)) + "\n")


def due_year():
    """Im Dezember das laufende Jahr, bis Mitte Januar noch das vergangene."""
    tm = time.localtime()
    if tm.tm_mon == 12:
        return tm.tm_year
    if tm.tm_mon == 1 and tm.tm_mday <= 15:
        return tm.tm_year - 1
    return None


class RecapApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id="org.frametide.Recap", flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)

    def setup_style(self):
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        ft.load_css()
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS) if hasattr(provider, "load_from_string") else provider.load_from_data(CSS, -1)
        Gtk.StyleContext.add_provider_for_display(Gtk.Widget.get_display(Gtk.Label()), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_command_line(self, command_line):
        args = command_line.get_arguments()[1:]
        if self.props.active_window:
            self.props.active_window.present()
            return 0
        tm = time.localtime()
        year = tm.tm_year - 1 if tm.tm_mon == 1 else tm.tm_year
        if "--year" in args and args.index("--year") + 1 < len(args):
            year = int(args[args.index("--year") + 1])
        if "--if-due" in args:
            year = due_year()
            if (year is None or str(year) in recap_data._read(SEEN).split()
                    or "boot=casper" in recap_data._read("/proc/cmdline")):
                return 0
            # Erst rechnen, dann nur zeigen, wenn es genug zu erzählen gibt
            self.hold()

            def ready(stats):
                if not isinstance(stats, Exception) and recap_data.has_enough(stats):
                    self.setup_style()
                    RecapWindow(self, stats).present()
                    mark_seen(year)
                self.release()  # erst nach dem Fenster, sonst beendet sich die App vorher
                return False
            ft.in_thread(lambda: recap_data.build(year), ready)
            return 0
        self.setup_style()
        RecapWindow(self, year=year).present()
        mark_seen(year)
        return 0


if __name__ == "__main__":
    sys.exit(RecapApp().run(sys.argv))
