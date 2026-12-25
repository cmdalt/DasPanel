#!/usr/bin/python3
"""Atölye kabuk bileşenlerini derler: third_party içindeki eklentiler ve shell altındakiler.

Kullanım: tools/build_shell.py HEDEF_DİZİN
Gerekli araçlar: glib-compile-schemas, glib-compile-resources, msgfmt
"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from atolye.components import BLUR, COMPONENTS, OWN, PANEL, TOPBAR  # noqa: E402

BLUR_STYLES = (
    "panel.css", "dash.css", "popup/base.css", "popup/light.css", "popup/dark.css",
    "popup/menu-items.css", "popup/unblurred.css", "overview.css", "appfolders.css",
    "panel-light-text.css",
)


def replace(path, old, new):
    """Metni tam bir kez değiştirir. Özgün kod değiştiyse derleme durur."""
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise SystemExit(f"{path}: beklenen metin {text.count(old)} kez bulundu: {old[:60]!r}")
    path.write_text(text.replace(old, new), encoding="utf-8")


def guard(target, class_name):
    """enable/disable yöntemlerini guard.js'nin denetimine verir."""
    shutil.copy(ROOT / "shell/guard.js", target / "guard.js")
    script = target / "extension.js"
    replace(script, f"export default class {class_name} extends Extension {{",
            "import { GuardedExtension } from './guard.js'\n\n"
            f"export default class {class_name} extends GuardedExtension {{")


def finish(target, component, version, domain):
    """Metadata, ayar şemaları ve çeviriler."""
    source = ROOT / "third_party" / component.name
    path = target / "metadata.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("extension-id", None)
    data.update({
        "uuid": component.uuid, "name": component.title, "version": version,
        "description": f"{component.based_on} {version} temel alınarak Atölye için hazırlandı.",
        "gettext-domain": domain, "atolye-original": component.original,
    })
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    shutil.copytree(source / "schemas", target / "schemas")
    subprocess.run(("glib-compile-schemas", "--strict", target / "schemas"), check=True)
    for po in sorted((source / "po").glob("*.po")):
        folder = target / "locale" / po.stem / "LC_MESSAGES"
        folder.mkdir(parents=True)
        subprocess.run(("msgfmt", "-o", folder / f"{domain}.mo", po), check=True)


def build_panel(output):
    source, target = ROOT / "third_party/panel", output / PANEL.uuid
    shutil.copytree(source / "src", target)
    shutil.copytree(source / "ui", target / "ui")
    shutil.copytree(source / "img", target / "img")
    shutil.copy(source / "media/dash-to-panel-logo-light.svg", target / "img")
    shutil.copy(source / "metadata.json", target)
    script = target / "extension.js"
    guard(target, "DashToPanelExtension")
    replace(script, "  async enable() {", "  async _startComponent() {")
    replace(script, "\n  disable() {", "\n  _stopComponent() {")
    # Sürüm bildirimi kullanıcıyı özgün eklentinin sayfasına götürür; Atölye'de gereksiz.
    text = script.read_text(encoding="utf-8")
    text, count = re.subn(
        r"\n    // if new version, display a notification.*?"
        r"SETTINGS\.set_int\('extension-version', this\.metadata\.version\)\n    }\n",
        "\n", text, flags=re.S)
    if count != 1:
        raise SystemExit("Panel: sürüm bildirimi bulunamadı")
    script.write_text(text, encoding="utf-8")
    replace(script, "w.title == 'Dash to Panel'", f"w.title == '{PANEL.title}'")
    replace(script, "if (SETTINGS.get_boolean('prefs-opened'))",
            "if (SETTINGS?.get_boolean('prefs-opened'))")
    replace(target / "appIcons.js", "_('Dash to Panel Settings')", "'Panel ayarları'")
    finish(target, PANEL, 74, "dash-to-panel")


def build_blur(output):
    source, target = ROOT / "third_party/blur", output / BLUR.uuid
    shutil.copytree(source / "src", target, ignore=shutil.ignore_patterns("styles"))
    (target / "stylesheet.css").write_text(
        "\n".join((source / "src/styles" / name).read_text(encoding="utf-8")
                  for name in BLUR_STYLES), encoding="utf-8")
    subprocess.run(("glib-compile-resources", f"--sourcedir={source / 'resources'}",
                    f"--target={target / 'resources.gresource'}",
                    source / "resources/blur-my-shell.gresource.xml"), check=True)
    shutil.copy(source / "metadata.json", target)
    script = target / "extension.js"
    guard(target, "BlurMyShell")
    replace(script, "\n    enable() {", "\n    _startComponent() {")
    replace(script, "\n    disable() {", "\n    _stopComponent() {")
    replace(target / "components/panel/panel_discovery.js",
            f"const DASH_TO_PANEL_UUID = '{PANEL.original}';",
            f"const DASH_TO_PANEL_UUIDS = ['{PANEL.uuid}', '{PANEL.original}'];")
    replace(target / "components/panel/panel_discovery.js",
            "if (extension.uuid !== DASH_TO_PANEL_UUID)",
            "if (!DASH_TO_PANEL_UUIDS.includes(extension.uuid))")
    replace(target / "components/panel/panel_discovery.js",
            "if (is_extension_active(DASH_TO_PANEL_UUID))",
            "if (global.dashToPanel && DASH_TO_PANEL_UUIDS.some(is_extension_active))")
    # Haber verilmeden yeniden başlayan panel de bulunsun (guard.js, _announce).
    replace(target / "components/panel/panel_discovery.js",
            "        this.connections.connect(\n            Main.extensionManager,\n"
            "            'extension-state-changed',\n            (_, extension) => {\n",
            "        ['extension-state-changed', 'atolye-component-changed'].forEach("
            "signal => this.connections.connect(\n            Main.extensionManager,\n"
            "            signal,\n            (_, extension) => {\n")
    replace(target / "components/panel/panel_discovery.js",
            "                    this.queue_stock_panel_rescan();\n                }\n            }\n        );",
            "                    this.queue_stock_panel_rescan();\n                }\n            }\n        ));")
    # Panelin kenar boşluğu varken arka plan grubu da boşluk kadar kayar; bulanıklık iki kez
    # kaymasın diye grubun yeri düşülür.
    placement = target / "components/panel/panel_background.js"
    replace(placement, "    return true;\n}",
            "    if (actors.is_dtp_panel) {\n"
            "        const { background_group } = actors.widgets;\n"
            "        background_group.get_allocation_box();\n"
            "        const [group_x, group_y] = background_group.get_position();\n"
            "        background.x -= group_x;\n"
            "        background.y -= group_y;\n"
            "    }\n\n"
            "    return true;\n}")
    # İçeriği kadar uzayan panel boşalınca genişliği sıfır olur. Bulanıklığın eski yeri ekranda
    # koyu bir çizgi olarak kalmasın diye panel yeniden dolana kadar tamamen kırpılır.
    replace(placement,
            "    if (!width || !height || !geometry_width || !geometry_height)\n"
            "        return false;\n",
            "    if (!width || !height || !geometry_width || !geometry_height) {\n"
            "        if (actors.static_blur)\n"
            "            background.set_clip(0, 0, 0, 0);\n"
            "        else\n"
            "            background.set_size(0, 0);\n"
            "        return false;\n"
            "    }\n")
    # Stili başka bir eklenti de yazabilir ve sondaki noktalı virgülü atabilir. Metin olarak
    # aranınca eski köşe kuralı bulunamıyor, stil durmadan uzuyor ve oturum donuyordu.
    replace(target / "components/panel/panel_style.js",
            "    const others = (panel.get_style() ?? '').replace(actors.radius_style ?? '', '')"
            ".replace(/[\\s;]+$/, '');\n",
            "    const split = text => (text ?? '').split(';').map(rule => rule.trim()).filter(Boolean);\n"
            "    const own = split(actors.radius_style);\n"
            "    const others = split(panel.get_style()).filter(rule => !own.includes(rule)).join('; ');\n")
    # Arka plan grubu panelden sonra yerleşirse yeniden hesaplanır.
    replace(target / "components/panel/index.js",
            "        this.connect_actor_signals(actors,\n            panel_box,\n",
            "        this.connect_actor_signals(actors, background_group, 'notify::allocation',\n"
            "            _ => this.queue_update_size(actors)\n"
            "        );\n"
            "        this.connect_actor_signals(actors,\n            panel_box,\n")
    # GObject tür adları süreç genelinde tektir. Özgün eklenti aynı oturumda yüklenmişse
    # aynı adlar ikinci kez kaydedilemez.
    registered = names = 0
    for path in target.rglob("*.js"):
        if "preferences" in path.parts:
            continue
        text, named = re.subn(r"""(GTypeName:\s*['"])""", r"\1Atolye",
                              path.read_text(encoding="utf-8"))
        text, unnamed = re.subn(r"registerClass\(\s*class (\w+)",
                                r"registerClass({ GTypeName: 'Atolye\1' }, class \1", text)
        registered += text.count("registerClass(")
        names += text.count("GTypeName:")
        if named or unnamed:
            path.write_text(text, encoding="utf-8")
    if registered != names:
        raise SystemExit(f"Bulanıklık: {registered} GObject türü, {names} ad bulundu")
    finish(target, BLUR, 80, BLUR.original)


def add_gaps(stylesheet, largest=60, edge=6):
    """Her aralık için bir sınıf. Boşluğun yarısı simgenin soluna, yarısı sağına konur.

    Son simge, küçük aralıklarda da ekranın kenarından en az edge piksel uzakta kalır.
    """
    with stylesheet.open("a", encoding="utf-8") as css:
        for gap in range(largest + 1):
            left, right = gap // 2, gap - gap // 2
            name = f"#panel .atolye-gap-{gap}"
            css.write(
                f"{name}.atolye-status.atolye-status.panel-button StIcon, "
                f"{name}.atolye-status.atolye-status.panel-button StLabel "
                f"{{ padding: 0 {right}px 0 {left}px !important; }}\n"
                f"{name}.atolye-status-clock.panel-button .clock "
                f"{{ padding-left: 0 !important; padding-right: 0 !important; "
                f"margin: 0 !important; }}\n"
                f"{name}.atolye-status-clock.panel-button "
                f"{{ -natural-hpadding: {max(right, 2)}px !important; "
                f"-minimum-hpadding: {max(right, 2)}px !important; }}\n"
                f"{name}.atolye-status-edge {{ padding-right: {max(edge - right, 0)}px; }}\n")
        css.write("#panel .atolye-status.atolye-status.panel-button .power-status StLabel "
                  "{ padding-left: 0 !important; }\n")


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    output = Path(sys.argv[1])
    for component in (*COMPONENTS, *OWN):
        if (output / component.uuid).exists():
            shutil.rmtree(output / component.uuid)
    build_panel(output)
    build_blur(output)
    for component in OWN:
        target = output / component.uuid
        shutil.copytree(ROOT / "shell" / component.name, target)
        if component.original:
            shutil.copy(ROOT / "shell/guard.js", target)
        if component.schema:
            subprocess.run(("glib-compile-schemas", "--strict", target / "schemas"), check=True)
    add_gaps(output / TOPBAR.uuid / "stylesheet.css")


if __name__ == "__main__":
    main()
