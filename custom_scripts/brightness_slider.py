#!/usr/bin/python3
"""Kleines GTK3-Fenster mit Slider zur Steuerung der Bildschirmhelligkeit
über Hyprlands Screen-Shader (~/.config/Shaders/shader.frag).
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

SHADER_DIR = Path.home() / ".config" / "Shaders"
SHADER_PATH = SHADER_DIR / "shader.frag"

MIN_BRIGHTNESS = 10   # Verhindert komplett schwarzen Bildschirm
MAX_BRIGHTNESS = 100
DEBOUNCE_MS = 60

DEFAULT_SHADER = """#version 300 es
precision mediump float;
in vec2 v_texcoord;
uniform sampler2D tex;
out vec4 fragColor;
void main() {
    vec4 pixColor = texture(tex, v_texcoord);
    fragColor = pixColor;
}
"""

MANAGED_BLOCK_RE = re.compile(
    r"[ \t]*//\s*Brightness \(managed by brightness_slider\)[ \t]*\n"
    r"[ \t]*pixColor\.rgb\s*\*=\s*([0-9]+(?:\.[0-9]+)?)\s*;[ \t]*\n?"
)

DIMMED_BLOCK_RE = re.compile(
    r"[ \t]*//\s*Brightness[ \t]*\n"
    r"[ \t]*pixColor\[0\]\s*\*=\s*([0-9]+(?:\.[0-9]+)?)\s*;[ \t]*\n"
    r"[ \t]*pixColor\[1\]\s*\*=\s*[0-9]+(?:\.[0-9]+)?\s*;[ \t]*\n"
    r"[ \t]*pixColor\[2\]\s*\*=\s*[0-9]+(?:\.[0-9]+)?\s*;[ \t]*\n?"
)

FRAG_COLOR_RE = re.compile(r"^([ \t]*)(fragColor\s*=\s*pixColor\s*;)", re.MULTILINE)


def read_shader_content(path: Path = SHADER_PATH) -> str:
    if path.exists():
        text = path.read_text(encoding="utf-8")
        if text.strip():
            return text
    return DEFAULT_SHADER


def parse_brightness(shader_text: str) -> int:
    for pattern in (MANAGED_BLOCK_RE, DIMMED_BLOCK_RE):
        match = pattern.search(shader_text)
        if match:
            percent = round(float(match.group(1)) * 100)
            return max(MIN_BRIGHTNESS, min(MAX_BRIGHTNESS, percent))
    return MAX_BRIGHTNESS


def build_shader(base_text: str, percent: int) -> str:
    cleaned = MANAGED_BLOCK_RE.sub("", base_text)
    cleaned = DIMMED_BLOCK_RE.sub("", cleaned)

    if not FRAG_COLOR_RE.search(cleaned):
        cleaned = DEFAULT_SHADER

    if percent >= 100:
        return cleaned

    factor = percent / 100.0

    def _insert(match: re.Match) -> str:
        indent, stmt = match.group(1), match.group(2)
        return (
            f"{indent}// Brightness (managed by brightness_slider)\n"
            f"{indent}pixColor.rgb *= {factor:.3f};\n"
            f"{indent}{stmt}"
        )

    return FRAG_COLOR_RE.sub(_insert, cleaned, count=1)


def write_shader_atomic(content: str, path: Path = SHADER_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp"
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


class BrightnessWindow(Gtk.Window):
    def __init__(self) -> None:
        super().__init__(title="Bildschirmhelligkeit")
        GLib.set_prgname("brightness-slider")

        self.base_shader = read_shader_content()
        initial_brightness = parse_brightness(self.base_shader)
        self._debounce_id: int | None = None
        self._pending_value: int | None = None

        # Feste Größe sorgt dafür, dass Hyprland das Fenster automatisch floating öffnet
        self.set_resizable(False)
        self.set_border_width(14)
        self.set_position(Gtk.WindowPosition.CENTER)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        vbox.set_size_request(300, -1)
        self.add(vbox)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_label = Gtk.Label(label="Helligkeit")
        title_label.set_xalign(0.0)

        self.value_label = Gtk.Label()
        self.value_label.set_xalign(1.0)
        self._update_label(initial_brightness)

        header.pack_start(title_label, True, True, 0)
        header.pack_end(self.value_label, False, False, 0)
        vbox.pack_start(header, False, False, 0)

        adjustment = Gtk.Adjustment(
            value=initial_brightness,
            lower=MIN_BRIGHTNESS,
            upper=MAX_BRIGHTNESS,
            step_increment=1,
            page_increment=5,
            page_size=0,
        )
        self.scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL,
            adjustment=adjustment,
        )
        self.scale.set_digits(0)
        self.scale.set_draw_value(False)
        self.scale.set_hexpand(True)
        self.scale.connect("value-changed", self._on_value_changed)
        vbox.pack_start(self.scale, False, False, 0)

        self.connect("key-press-event", self._on_key_press)
        self.connect("destroy", self._on_destroy)

        self.show_all()
        self.scale.grab_focus()

    def _update_label(self, percent: int) -> None:
        self.value_label.set_markup(f"<b>{percent} %</b>")

    def _on_value_changed(self, scale: Gtk.Scale) -> None:
        percent = int(round(scale.get_value()))
        self._update_label(percent)
        self._pending_value = percent

        if self._debounce_id is None:
            self._debounce_id = GLib.timeout_add(DEBOUNCE_MS, self._flush_update)

    def _flush_update(self) -> bool:
        self._debounce_id = None
        if self._pending_value is not None:
            percent = self._pending_value
            self._pending_value = None
            self._apply_brightness(percent)
        return False

    def _apply_brightness(self, percent: int) -> None:
        shader_code = build_shader(self.base_shader, percent)
        write_shader_atomic(shader_code)

        result = subprocess.run(
            ["hyprctl", "reload", "config-only"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )
        if result.returncode != 0 or result.stdout.strip() != "ok":
            subprocess.run(
                ["hyprctl", "reload"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

    def _on_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        if event.keyval in (Gdk.KEY_Escape, Gdk.KEY_q):
            self.close()
            return True
        if event.keyval in (Gdk.KEY_r, Gdk.KEY_0):
            self.scale.set_value(MAX_BRIGHTNESS)
            return True
        return False

    def _on_destroy(self, _widget: Gtk.Widget) -> None:
        if self._debounce_id is not None:
            GLib.source_remove(self._debounce_id)
            self._debounce_id = None
        if self._pending_value is not None:
            percent = self._pending_value
            self._pending_value = None
            self._apply_brightness(percent)
        Gtk.main_quit()


def main() -> int:
    BrightnessWindow()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
