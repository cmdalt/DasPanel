#!/usr/bin/python3
"""Atölye kabuk bileşenlerini derler: third_party içindeki eklentiler ve shell altındakiler.

Kullanım: tools/build_shell.py HEDEF_DİZİN
Gerekli araçlar: glib-compile-schemas, msgfmt
"""

import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from atolye.components import COMPONENTS, OWN, PANEL, TOPBAR  # noqa: E402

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


def _po_unescape(text):
    """PO string içindeki kaçış dizilerini çözer."""
    out = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            out.append({"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}.get(nxt, nxt))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def compile_po(po_path, mo_path):
    """msgfmt olmadığında temel PO -> MO derleyici (gettext LE 0x950412de)."""
    messages = {}
    msgid = msgstr = None
    field = None
    skip_entry = False

    def flush():
        nonlocal msgid, msgstr, field, skip_entry
        if not skip_entry and msgid is not None and msgstr is not None and (msgid == "" or msgstr != ""):
            messages[msgid] = msgstr
        msgid = msgstr = field = None
        skip_entry = False

    for raw in po_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        if line.startswith("#"):
            if line.startswith("#,") and "fuzzy" in line:
                skip_entry = True
            continue
        if line.startswith("msgid_plural ") or line.startswith("msgstr["):
            # Çoğul biçimleri basit yedek derleyicide atlanır.
            skip_entry = True
            field = None
            continue
        if line.startswith("msgctxt "):
            skip_entry = True
            field = None
            continue
        if line.startswith("msgid "):
            flush()
            m = re.match(r'^msgid\s+"(.*)"$', line)
            if m:
                msgid = _po_unescape(m.group(1))
                field = "msgid"
        elif line.startswith("msgstr "):
            m = re.match(r'^msgstr\s+"(.*)"$', line)
            if m:
                msgstr = _po_unescape(m.group(1))
                field = "msgstr"
        elif line.startswith('"') and line.endswith('"') and field:
            chunk = _po_unescape(line[1:-1])
            if field == "msgid" and msgid is not None:
                msgid += chunk
            elif field == "msgstr" and msgstr is not None:
                msgstr += chunk
    flush()

    keys = sorted(messages.keys(), key=lambda s: s.encode("utf-8"))
    kencoded = [k.encode("utf-8") for k in keys]
    vencoded = [messages[k].encode("utf-8") for k in keys]
    n = len(keys)
    header_size = 7 * 4
    table_size = n * 8
    orig_offset = header_size
    trans_offset = orig_offset + table_size
    data_offset = trans_offset + table_size

    orig_table = []
    trans_table = []
    orig_blob = bytearray()
    trans_blob = bytearray()
    for kb, vb in zip(kencoded, vencoded):
        orig_table.append((len(kb), data_offset + len(orig_blob)))
        orig_blob.extend(kb + b"\x00")
    trans_base = data_offset + len(orig_blob)
    for vb in vencoded:
        trans_table.append((len(vb), trans_base + len(trans_blob)))
        trans_blob.extend(vb + b"\x00")

    with mo_path.open("wb") as f:
        f.write(struct.pack("<Iiiiiii", 0x950412DE, 0, n, orig_offset, trans_offset, 0, 0))
        for length, off in orig_table:
            f.write(struct.pack("<ii", length, off))
        for length, off in trans_table:
            f.write(struct.pack("<ii", length, off))
        f.write(orig_blob)
        f.write(trans_blob)


def finish(target, component, version, domain, patch=None):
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
    if patch:
        patch(target)
    subprocess.run(("glib-compile-schemas", "--strict", target / "schemas"), check=True)
    msgfmt = shutil.which("msgfmt")
    for po in sorted((source / "po").glob("*.po")):
        folder = target / "locale" / po.stem / "LC_MESSAGES"
        folder.mkdir(parents=True)
        mo = folder / f"{domain}.mo"
        if msgfmt:
            subprocess.run((msgfmt, "-o", mo, po), check=True)
        else:
            compile_po(po, mo)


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
    # Önizleme penceresi buzlu camdır; başlığın kendi zemini camı örterdi.
    replace(target / "windowPreview.js", "this._getBackgroundColor(HEADER_COLOR_OFFSET, 1)",
            "this._getBackgroundColor(HEADER_COLOR_OFFSET, 0)")
    merge_top_bar(target)
    dodge_floating_dock(target)
    draggable_show_apps(target)
    finish(target, PANEL, 74, "dash-to-panel", add_merged_key)


def add_merged_key(target):
    """Varsayılan düzen macOS'tur: üstte ince menü çubuğu, altta zeminsiz Dock."""
    schema = target / "schemas/org.gnome.shell.extensions.dash-to-panel.gschema.xml"
    replace(schema,
            '    <key type="b" name="stockgs-keep-top-panel">\n      <default>false</default>\n',
            '    <key type="b" name="atolye-merged">\n'
            "      <default>false</default>\n"
            "      <summary>Üst çubuk ile panel tek panel olsun</summary>\n"
            "    </key>\n"
            '    <key type="s" name="atolye-group-position">\n'
            "      <choices>\n"
            "        <choice value='left'/><choice value='center'/><choice value='right'/>\n"
            "      </choices>\n"
            "      <default>'left'</default>\n"
            "      <summary>Tek panelde uygulama grubunun yeri</summary>\n"
            "    </key>\n"
            '    <key type="i" name="atolye-show-apps-index">\n'
            "      <default>-1</default>\n"
            "      <summary>Başlat düğmesinin Dock içindeki sırası</summary>\n"
            "    </key>\n"
            '    <key type="b" name="stockgs-keep-top-panel">\n      <default>true</default>\n')
    for old, new in (
        ('    <key type="i" name="panel-size">\n      <default>48</default>\n',
         '    <key type="i" name="panel-size">\n      <default>50</default>\n'),
        ('    <key type="i" name="panel-top-bottom-margins">\n        <default>0</default>\n',
         '    <key type="i" name="panel-top-bottom-margins">\n        <default>8</default>\n'),
        ('    <key type="i" name="global-border-radius">\n        <default>0</default>\n',
         '    <key type="i" name="global-border-radius">\n        <default>5</default>\n'),
        ('    <key type="b" name="trans-use-custom-opacity">\n      <default>false</default>\n',
         '    <key type="b" name="trans-use-custom-opacity">\n      <default>true</default>\n'),
        ('    <key type="d" name="trans-panel-opacity">\n      <default>0.4</default>\n',
         '    <key type="d" name="trans-panel-opacity">\n      <default>0.0</default>\n'),
        ('    <key type="b" name="trans-use-custom-bg">\n      <default>false</default>\n',
         '    <key type="b" name="trans-use-custom-bg">\n      <default>true</default>\n'),
        ('    <key type="s" name="trans-bg-color">\n      <default>"#000"</default>\n',
         '    <key type="s" name="trans-bg-color">\n      <default>"#1c1e26"</default>\n'),
        ('    <key name="dot-style-focused" enum="org.gnome.shell.extensions.dash-to-panel.dotStyle">\n      <default>\'METRO\'</default>\n',
         '    <key name="dot-style-focused" enum="org.gnome.shell.extensions.dash-to-panel.dotStyle">\n      <default>\'DOTS\'</default>\n'),
        ('    <key name="dot-style-unfocused" enum="org.gnome.shell.extensions.dash-to-panel.dotStyle">\n      <default>\'METRO\'</default>\n',
         '    <key name="dot-style-unfocused" enum="org.gnome.shell.extensions.dash-to-panel.dotStyle">\n      <default>\'DOTS\'</default>\n'),
        ('    <key type="i" name="dot-size">\n      <default>3</default>\n',
         '    <key type="i" name="dot-size">\n      <default>4</default>\n'),
        ('    <key type="b" name="dot-color-override">\n      <default>false</default>\n',
         '    <key type="b" name="dot-color-override">\n      <default>true</default>\n'),
        ('    <key type="s" name="dot-color-1">\n      <default>"#5294e2"</default>\n',
         '    <key type="s" name="dot-color-1">\n      <default>"rgba(255,255,255,0.88)"</default>\n'),
        ('    <key type="s" name="dot-color-2">\n      <default>"#5294e2"</default>\n',
         '    <key type="s" name="dot-color-2">\n      <default>"rgba(255,255,255,0.88)"</default>\n'),
        ('    <key type="s" name="dot-color-3">\n      <default>"#5294e2"</default>\n',
         '    <key type="s" name="dot-color-3">\n      <default>"rgba(255,255,255,0.88)"</default>\n'),
        ('    <key type="s" name="dot-color-4">\n      <default>"#5294e2"</default>\n',
         '    <key type="s" name="dot-color-4">\n      <default>"rgba(255,255,255,0.88)"</default>\n'),
        ('    <key type="b" name="focus-highlight">\n      <default>true</default>\n',
         '    <key type="b" name="focus-highlight">\n      <default>false</default>\n'),
        ('    <key type="b" name="highlight-appicon-hover">\n      <default>true</default>\n',
         '    <key type="b" name="highlight-appicon-hover">\n      <default>false</default>\n'),
        ('    <key name="animate-appicon-hover-animation-type" enum="org.gnome.shell.extensions.dash-to-panel.appIconHoverAnimationType">\n      <default>\'SIMPLE\'</default>\n',
         '    <key name="animate-appicon-hover-animation-type" enum="org.gnome.shell.extensions.dash-to-panel.appIconHoverAnimationType">\n      <default>\'PLANK\'</default>\n'),
        ('    <key type="a{sd}" name="animate-appicon-hover-animation-zoom">\n      <default>{\'SIMPLE\':1,\'RIPPLE\':1.25,\'PLANK\':2}</default>\n',
         '    <key type="a{sd}" name="animate-appicon-hover-animation-zoom">\n      <default>{\'SIMPLE\':1,\'RIPPLE\':1.25,\'PLANK\':1.45}</default>\n'),
        ('    <key type="i" name="appicon-margin">\n        <default>8</default>\n',
         '    <key type="i" name="appicon-margin">\n        <default>4</default>\n'),
        ('    <key type="b" name="hide-overview-on-startup">\n      <default>false</default>\n',
         '    <key type="b" name="hide-overview-on-startup">\n      <default>true</default>\n'),
        ('    <key type="b" name="show-window-previews">\n      <default>true</default>\n',
         '    <key type="b" name="show-window-previews">\n      <default>false</default>\n'),
        ('    <key type="b" name="intellihide-hide-from-windows">\n      <default>false</default>\n',
         '    <key type="b" name="intellihide-hide-from-windows">\n      <default>true</default>\n'),
        ('    <key name="intellihide-behaviour" enum="org.gnome.shell.extensions.dash-to-panel.proximityBehavior">\n      <default>\'FOCUSED_WINDOWS\'</default>\n',
         '    <key name="intellihide-behaviour" enum="org.gnome.shell.extensions.dash-to-panel.proximityBehavior">\n      <default>\'ALL_WINDOWS\'</default>\n'),
        ('    <key type="b" name="intellihide">\n      <default>false</default>\n',
         '    <key type="b" name="intellihide">\n      <default>true</default>\n'),
        ('    <key type="i" name="leftbox-padding">\n        <default>-1</default>\n',
         '    <key type="i" name="leftbox-padding">\n        <default>12</default>\n'),
        ('    <key type="i" name="status-icon-padding">\n        <default>-1</default>\n',
         '    <key type="i" name="status-icon-padding">\n        <default>10</default>\n'),
        ('    <key type="i" name="tray-padding">\n        <default>-1</default>\n',
         '    <key type="i" name="tray-padding">\n        <default>8</default>\n'),
        ('    <key type="b" name="trans-border-use-custom-color">\n      <default>false</default>\n',
         '    <key type="b" name="trans-border-use-custom-color">\n      <default>true</default>\n'),
        ('    <key type="i" name="trans-border-width">\n      <default>1</default>\n',
         '    <key type="i" name="trans-border-width">\n      <default>10</default>\n'),
        ('    <key type="d" name="trans-dynamic-anim-target">\n      <default>0.8</default>\n',
         '    <key type="d" name="trans-dynamic-anim-target">\n      <default>0.5</default>\n'),
        ('    <key type="i" name="trans-dynamic-anim-time">\n      <default>300</default>\n',
         '    <key type="i" name="trans-dynamic-anim-time">\n      <default>200</default>\n'),
        ('    <key type="i" name="trans-dynamic-distance">\n      <default>20</default>\n',
         '    <key type="i" name="trans-dynamic-distance">\n      <default>0</default>\n'),
        ('    <key type="d" name="trans-gradient-bottom-opacity">\n      <default>0.2</default>\n',
         '    <key type="d" name="trans-gradient-bottom-opacity">\n      <default>0.0</default>\n'),
        ('    <key type="a{si}" name="animate-appicon-hover-animation-extent">\n      <default>{\'RIPPLE\':4,\'PLANK\':4}</default>\n',
         '    <key type="a{si}" name="animate-appicon-hover-animation-extent">\n      <default>{\'RIPPLE\':4,\'PLANK\':4,\'SIMPLE\':1}</default>\n'),
    ):
        replace(schema, old, new)


def dodge_floating_dock(target):
    """Yüzen Dock'un gerçek kapladığı alanı izleyerek yalnızca çakışma olduğunda gizlenmesini sağlar."""
    intellihide = target / "intellihide.js"
    proximity = target / "proximity.js"
    replace(
        intellihide,
        "      let watched = SETTINGS.get_boolean('intellihide-hide-from-windows')\n"
        "        ? this._panelBox.get_parent()\n",
        "      let clipContainer = this._panelBox.get_parent()\n"
        "      clipContainer._dtpPanel = this._dtpPanel\n"
        "      let watched = SETTINGS.get_boolean('intellihide-hide-from-windows')\n"
        "        ? clipContainer\n",
    )
    replace(
        proximity,
        "    this._allocationChangedId = actor.connect('notify::allocation', () =>\n"
        "      this._updateWatchRect(),\n"
        "    )\n\n"
        "    this._updateWatchRect()\n"
        "  }\n\n"
        "  destroy() {\n"
        "    this.actor.disconnect(this._allocationChangedId)\n"
        "  }\n\n"
        "  _updateWatchRect() {\n"
        "    let [actorX, actorY] = this.actor.get_position()\n\n"
        "    this.rect = new Mtk.Rectangle({\n"
        "      x: actorX - this.threshold[0],\n"
        "      y: actorY - this.threshold[1],\n"
        "      width: this.actor.width + this.threshold[0] * 2,\n"
        "      height: this.actor.height + this.threshold[1] * 2,\n"
        "    })\n"
        "  }",
        "    this._allocationChangedId = actor.connect('notify::allocation', () =>\n"
        "      this._updateWatchRect(),\n"
        "    )\n"
        "    this._panelActor = actor._dtpPanel ?? null\n"
        "    this._panelAllocationChangedId = this._panelActor\n"
        "      ? this._panelActor.connect('notify::allocation', () =>\n"
        "          this._updateWatchRect(),\n"
        "        )\n"
        "      : 0\n\n"
        "    this._updateWatchRect()\n"
        "  }\n\n"
        "  destroy() {\n"
        "    this.actor.disconnect(this._allocationChangedId)\n"
        "    if (this._panelAllocationChangedId && this._panelActor) {\n"
        "      this._panelActor.disconnect(this._panelAllocationChangedId)\n"
        "      this._panelAllocationChangedId = 0\n"
        "    }\n"
        "  }\n\n"
        "  _updateWatchRect() {\n"
        "    let [actorX, actorY] = this.actor.get_position()\n"
        "    let x = actorX\n"
        "    let y = actorY\n"
        "    let width = this.actor.width\n"
        "    let height = this.actor.height\n"
        "    let panel = this.actor._dtpPanel\n\n"
        "    if (panel?.geom?.dynamic) {\n"
        "      let alloc = panel.allocation\n"
        "      if (panel.geom.vertical) {\n"
        "        let span = alloc ? alloc.y2 - alloc.y1 : 0\n"
        "        if (span > 0) {\n"
        "          y = actorY + alloc.y1\n"
        "          height = span\n"
        "        }\n"
        "      } else {\n"
        "        let span = alloc ? alloc.x2 - alloc.x1 : 0\n"
        "        if (span > 0) {\n"
        "          x = actorX + alloc.x1\n"
        "          width = span\n"
        "        }\n"
        "      }\n"
        "    }\n\n"
        "    let rect = new Mtk.Rectangle({\n"
        "      x: Math.round(x - this.threshold[0]),\n"
        "      y: Math.round(y - this.threshold[1]),\n"
        "      width: Math.round(width + this.threshold[0] * 2),\n"
        "      height: Math.round(height + this.threshold[1] * 2),\n"
        "    })\n"
        "    let prev = this.rect\n"
        "    this.rect = rect\n\n"
        "    if (\n"
        "      prev &&\n"
        "      (prev.x !== rect.x ||\n"
        "        prev.y !== rect.y ||\n"
        "        prev.width !== rect.width ||\n"
        "        prev.height !== rect.height)\n"
        "    )\n"
        "      this._onRectChanged?.()\n"
        "  }",
    )
    replace(
        proximity,
        "    this._watches[this._counter] = watch\n",
        "    watch._onRectChanged = () => this._queueUpdate()\n"
        "    this._watches[this._counter] = watch\n",
    )
    replace(
        proximity,
        "      [global.window_manager, 'switch-workspace', () => this._queueUpdate()],\n",
        "      [\n"
        "        global.window_manager,\n"
        "        ['switch-workspace', 'minimize', 'unminimize', 'destroy', 'size-changed'],\n"
        "        () => this._queueUpdate(),\n"
        "      ],\n",
    )


def draggable_show_apps(target):
    """Başlat düğmesini Dock simgeleri arasına taşır ve sürüklenip sıralanabilir yapar."""
    app_icons = target / "appIcons.js"
    panel = target / "panel.js"
    taskbar = target / "taskbar.js"

    replace(
        app_icons,
        "    this.realShowAppsIcon._dtpPanel = dtpPanel\n"
        "    Taskbar.extendDashItemContainer(this.realShowAppsIcon)\n\n"
        "    let customIconPath = SETTINGS.get_string('show-apps-icon-file')\n",
        "    this.realShowAppsIcon._dtpPanel = dtpPanel\n"
        "    Taskbar.extendDashItemContainer(this.realShowAppsIcon)\n"
        "    this.realShowAppsIcon._isShowAppsIcon = true\n"
        "    this.realShowAppsIcon._dashItemContainer = this.realShowAppsIcon\n"
        "    this.realShowAppsIcon.handleDragOver = () =>\n"
        "      DND.DragMotionResult.CONTINUE\n"
        "    this.realShowAppsIcon.acceptDrop = () => false\n\n"
        "    let customIconPath = SETTINGS.get_string('show-apps-icon-file')\n\n"
        "    this.realShowAppsIcon.getDragActor = () => {\n"
        "      let size = dtpPanel.taskbar?.iconSize || 32\n"
        "      let actor = new St.Icon({\n"
        "        icon_name: 'view-app-grid-symbolic',\n"
        "        icon_size: size,\n"
        "        style_class: 'show-apps-icon',\n"
        "      })\n"
        "      if (customIconPath) {\n"
        "        actor.gicon = new Gio.FileIcon({\n"
        "          file: Gio.File.new_for_path(customIconPath),\n"
        "        })\n"
        "      }\n"
        "      return actor\n"
        "    }\n"
        "    this.realShowAppsIcon.getDragActorSource = () =>\n"
        "      this.realShowAppsIcon.icon\n\n"
        "    this._dragging = false\n"
        "    this._draggable = DND.makeDraggable(this.actor, {\n"
        "      timeoutThreshold: 200,\n"
        "    })\n"
        "    let origStartDrag = this._draggable.startDrag.bind(this._draggable)\n"
        "    this._draggable.startDrag = (...args) => {\n"
        "      if (SETTINGS.get_boolean('taskbar-locked')) {\n"
        "        this._draggable.fakeRelease()\n"
        "        return\n"
        "      }\n"
        "      origStartDrag(...args)\n"
        "    }\n"
        "    this._draggable.connect('drag-begin', () => {\n"
        "      this._removeMenuTimeout()\n"
        "      this.realShowAppsIcon.hideLabel?.()\n"
        "      this._dragging = true\n"
        "      this.realShowAppsIcon.opacity = 0\n"
        "      this.realShowAppsIcon.isDragged = 1\n"
        "      dtpPanel.taskbar?._dropIconAnimations()\n"
        "      Main.overview.beginItemDrag(this.realShowAppsIcon)\n"
        "    })\n"
        "    this._draggable.connect('drag-cancelled', () => {\n"
        "      this._dragging = false\n"
        "      Main.overview.cancelledItemDrag(this.realShowAppsIcon)\n"
        "    })\n"
        "    this._draggable.connect('drag-end', () => {\n"
        "      this._dragging = false\n"
        "      this.realShowAppsIcon.opacity = 255\n"
        "      delete this.realShowAppsIcon.isDragged\n"
        "      Main.overview.endItemDrag(this.realShowAppsIcon)\n"
        "    })\n",
    )
    replace(
        app_icons,
        "    SETTINGS.disconnect(this._changedAppIconPaddingId)\n\n"
        "    this.realShowAppsIcon.destroy()\n",
        "    SETTINGS.disconnect(this._changedAppIconPaddingId)\n\n"
        "    if (this._dragging) {\n"
        "      this._dragging = false\n"
        "      Main.overview.endItemDrag(this.realShowAppsIcon)\n"
        "    }\n\n"
        "    this.realShowAppsIcon.destroy()\n",
    )

    replace(
        panel,
        "      this.showAppsIconWrapper = new AppIcons.ShowAppsIconWrapper(this)\n"
        "      this.panel.add_child(this.showAppsIconWrapper.realShowAppsIcon)\n",
        "      this.showAppsIconWrapper = new AppIcons.ShowAppsIconWrapper(this)\n",
    )
    replace(
        panel,
        "        if (allocationMap.actor) {\n"
        "          allocationMap.actor.visible = pos.visible\n\n"
        "          if (!pos.visible) return\n",
        "        if (allocationMap.actor) {\n"
        "          allocationMap.actor.visible = pos.visible\n\n"
        "          if (!pos.visible || pos.element == Pos.SHOW_APPS_BTN) return\n",
    )
    replace(
        panel,
        "    handleDragOver(source) {\n"
        "      if (\n"
        "        source == Main.xdndHandler &&\n"
        "        Main.overview.shouldToggleByCornerOrButton()\n"
        "      ) {\n"
        "        this.panelManager.showFocusedAppInOverview(null, true)\n"
        "        Main.overview.show()\n"
        "      }\n\n"
        "      return DND.DragMotionResult.CONTINUE\n"
        "    }\n",
        "    handleDragOver(source, actor, x, y) {\n"
        "      if (source?._isShowAppsIcon && this.taskbar) {\n"
        "        let [stageX, stageY] = global.get_pointer()\n"
        "        let [ok, tx, ty] =\n"
        "          this.taskbar._container.transform_stage_point(stageX, stageY)\n"
        "        if (ok) return this.taskbar.handleDragOver(source, actor, tx, ty)\n"
        "      }\n\n"
        "      if (\n"
        "        source == Main.xdndHandler &&\n"
        "        Main.overview.shouldToggleByCornerOrButton()\n"
        "      ) {\n"
        "        this.panelManager.showFocusedAppInOverview(null, true)\n"
        "        Main.overview.show()\n"
        "      }\n\n"
        "      return DND.DragMotionResult.CONTINUE\n"
        "    }\n\n"
        "    acceptDrop(source) {\n"
        "      if (source?._isShowAppsIcon && this.taskbar)\n"
        "        return this.taskbar.acceptDrop(source)\n\n"
        "      return false\n"
        "    }\n",
    )

    replace(
        taskbar,
        "    this._hookUpLabel(this._showAppsIcon, this._showAppsIconWrapper)\n",
        "    this._hookUpLabel(this._showAppsIcon, this._showAppsIconWrapper)\n"
        "    this._showAppsIcon.x_expand = false\n"
        "    this._showAppsIcon.y_expand = false\n"
        "    this._showAppsIcon.x_align = Clutter.ActorAlign.CENTER\n"
        "    this._showAppsIcon.y_align = Clutter.ActorAlign.CENTER\n"
        "    this._box.add_child(this._showAppsIcon)\n",
    )
    replace(
        taskbar,
        "      [\n"
        "        SETTINGS,\n"
        "        'changed::group-apps',\n",
        "      [\n"
        "        SETTINGS,\n"
        "        'changed::atolye-show-apps-index',\n"
        "        () => this._placeShowAppsIcon(),\n"
        "      ],\n"
        "      [\n"
        "        SETTINGS,\n"
        "        'changed::group-apps',\n",
    )
    replace(
        taskbar,
        "    this._signalsHandler = 0\n\n"
        "    this._container.destroy()\n",
        "    this._signalsHandler = 0\n\n"
        "    if (this._showAppsIcon.get_parent() === this._box)\n"
        "      this._box.remove_child(this._showAppsIcon)\n\n"
        "    this._container.destroy()\n",
    )
    replace(
        taskbar,
        "    if (this._box.get_n_children() == 0) {\n",
        "    if (this._getTaskbarIcons().length == 0 && !this._showAppsIcon.visible) {\n",
    )
    replace(
        taskbar,
        "    if (this._dragInfo) {\n"
        "      this._box.set_child_at_index(\n"
        "        this._dragInfo[1]._dashItemContainer,\n"
        "        this._dragInfo[0],\n"
        "      )\n"
        "    }\n",
        "    if (this._dragInfo) {\n"
        "      if (this._dragInfo[1]._isShowAppsIcon) {\n"
        "        this._placeShowAppsIcon()\n"
        "      } else {\n"
        "        if (this._showAppsIcon.get_parent() === this._box)\n"
        "          this._box.set_child_above_sibling(this._showAppsIcon, null)\n"
        "        this._box.set_child_at_index(\n"
        "          this._dragInfo[1]._dashItemContainer,\n"
        "          this._dragInfo[0],\n"
        "        )\n"
        "        this._placeShowAppsIcon()\n"
        "      }\n"
        "    }\n",
    )
    replace(
        taskbar,
        "    let showAppsHovered = this._showAppsIcon.contains(dragEvent.targetActor)\n\n"
        "    if (showAppsHovered) this._showAppsIcon.setDragApp(app)\n"
        "    else this._showAppsIcon.setDragApp(null)\n",
        "    this._showAppsIcon.setDragApp(null)\n",
    )
    replace(
        taskbar,
        "  _getTaskbarIcons(includeAnimated) {\n"
        "    return this._box.get_children().filter(function (actor) {\n"
        "      return (\n"
        "        actor.child &&\n"
        "        actor.child._delegate &&\n"
        "        actor.child._delegate.icon &&\n"
        "        (includeAnimated || !actor.animatingOut)\n"
        "      )\n"
        "    })\n"
        "  }\n",
        "  _getTaskbarIcons(includeAnimated) {\n"
        "    return this._box.get_children().filter(function (actor) {\n"
        "      return (\n"
        "        !actor._isShowAppsIcon &&\n"
        "        actor.child &&\n"
        "        actor.child._delegate &&\n"
        "        actor.child._delegate.icon &&\n"
        "        (includeAnimated || !actor.animatingOut)\n"
        "      )\n"
        "    })\n"
        "  }\n\n"
        "  _getDockItems() {\n"
        "    return this._box.get_children().filter((actor) => {\n"
        "      return (\n"
        "        actor.visible &&\n"
        "        !actor.animatingOut &&\n"
        "        (actor._isShowAppsIcon ||\n"
        "          (actor.child && actor.child._delegate && actor.child._delegate.icon))\n"
        "      )\n"
        "    })\n"
        "  }\n\n"
        "  _placeShowAppsIcon() {\n"
        "    if (this._showAppsIcon.get_parent() !== this._box) return\n\n"
        "    let appCount = this._getTaskbarIcons().length\n"
        "    let saved = SETTINGS.get_int('atolye-show-apps-index')\n"
        "    let index = saved < 0 ? appCount : Math.min(saved, appCount)\n\n"
        "    this._box.set_child_at_index(this._showAppsIcon, index)\n"
        "  }\n",
    )
    replace(
        taskbar,
        "    //if needed, reorder the existing appIcons and create the missing ones\n"
        "    let currentPosition = 0\n",
        "    //if needed, reorder the existing appIcons and create the missing ones\n"
        "    let draggedShowAppsPos = this._showAppsIcon.isDragged\n"
        "      ? this._box.get_children().indexOf(this._showAppsIcon)\n"
        "      : -1\n"
        "    if (this._showAppsIcon.get_parent() === this._box)\n"
        "      this._box.set_child_above_sibling(this._showAppsIcon, null)\n"
        "    let currentPosition = 0\n",
    )
    replace(
        taskbar,
        "        ++currentPosition\n"
        "      }\n"
        "    }\n\n"
        "    this._adjustIconSize()\n",
        "        ++currentPosition\n"
        "      }\n"
        "    }\n\n"
        "    if (draggedShowAppsPos >= 0) {\n"
        "      this._box.set_child_at_index(\n"
        "        this._showAppsIcon,\n"
        "        Math.min(draggedShowAppsPos, this._getTaskbarIcons().length),\n"
        "      )\n"
        "    } else {\n"
        "      this._placeShowAppsIcon()\n"
        "    }\n\n"
        "    this._adjustIconSize()\n",
    )
    replace(
        taskbar,
        "  handleDragOver(source, actor, x, y) {\n"
        "    if (source == Main.xdndHandler) return DND.DragMotionResult.CONTINUE\n",
        "  handleDragOver(source, actor, x, y) {\n"
        "    if (source == Main.xdndHandler) return DND.DragMotionResult.CONTINUE\n\n"
        "    if (source._isShowAppsIcon) {\n"
        "      if (\n"
        "        !this._box.contains(source) ||\n"
        "        !SETTINGS.is_writable('atolye-show-apps-index')\n"
        "      )\n"
        "        return DND.DragMotionResult.NO_DROP\n\n"
        "      let isVertical = this.dtpPanel.geom.vertical\n"
        "      let sizeProp = isVertical ? 'height' : 'width'\n"
        "      let posProp = isVertical ? 'y' : 'x'\n"
        "      let pos = isVertical ? y : x\n"
        "      let items = this._getDockItems()\n"
        "      let sourceIndex = items.indexOf(source)\n\n"
        "      if (sourceIndex < 0) return DND.DragMotionResult.NO_DROP\n\n"
        "      if (!this._dragInfo) {\n"
        "        this._dragInfo = [sourceIndex, source]\n"
        "      }\n\n"
        "      let hoveredIndex = Utils.findIndex(\n"
        "        items,\n"
        "        (item) =>\n"
        "          pos >= item[posProp] && pos <= item[posProp] + item[sizeProp],\n"
        "      )\n"
        "      if (hoveredIndex < 0 && items.length > 0) {\n"
        "        hoveredIndex = pos < items[0][posProp] ? 0 : items.length - 1\n"
        "      }\n\n"
        "      if (hoveredIndex >= 0) {\n"
        "        let isLeft =\n"
        "          pos < items[hoveredIndex][posProp] + items[hoveredIndex][sizeProp] * 0.5\n\n"
        "        if (\n"
        "          !(\n"
        "            hoveredIndex === sourceIndex ||\n"
        "            (isLeft && hoveredIndex - 1 == sourceIndex) ||\n"
        "            (!isLeft && hoveredIndex + 1 == sourceIndex)\n"
        "          )\n"
        "        ) {\n"
        "          let targetBoxIndex = this._box\n"
        "            .get_children()\n"
        "            .indexOf(items[hoveredIndex])\n"
        "          this._box.set_child_at_index(source, targetBoxIndex)\n\n"
        "          if (targetBoxIndex > 1)\n"
        "            Utils.ensureActorVisibleInScrollView(\n"
        "              this._scrollView,\n"
        "              this._box.get_children()[targetBoxIndex - 1],\n"
        "              this._scrollView._dtpFadeSize,\n"
        "            )\n"
        "          if (targetBoxIndex < this._box.get_children().length - 1)\n"
        "            Utils.ensureActorVisibleInScrollView(\n"
        "              this._scrollView,\n"
        "              this._box.get_children()[targetBoxIndex + 1],\n"
        "              this._scrollView._dtpFadeSize,\n"
        "            )\n"
        "        }\n"
        "      }\n\n"
        "      return DND.DragMotionResult.MOVE_DROP\n"
        "    }\n",
    )
    replace(
        taskbar,
        "      this._box.insert_child_above(source._dashItemContainer, null)\n",
        "      this._box.insert_child_above(source._dashItemContainer, null)\n"
        "      this._placeShowAppsIcon()\n",
    )
    replace(
        taskbar,
        "        this._box.set_child_at_index(source._dashItemContainer, hoveredIndex)\n\n"
        "        // Ensure the next and previous icon are visible when moving the icon\n"
        "        // (I assume there's room for both of them)\n"
        "        if (hoveredIndex > 1)\n"
        "          Utils.ensureActorVisibleInScrollView(\n"
        "            this._scrollView,\n"
        "            this._box.get_children()[hoveredIndex - 1],\n"
        "            this._scrollView._dtpFadeSize,\n"
        "          )\n"
        "        if (hoveredIndex < this._box.get_children().length - 1)\n"
        "          Utils.ensureActorVisibleInScrollView(\n"
        "            this._scrollView,\n"
        "            this._box.get_children()[hoveredIndex + 1],\n"
        "            this._scrollView._dtpFadeSize,\n"
        "          )\n",
        "        let targetBoxIndex = this._box\n"
        "          .get_children()\n"
        "          .indexOf(currentAppIcons[hoveredIndex]._dashItemContainer)\n"
        "        this._box.set_child_at_index(source._dashItemContainer, targetBoxIndex)\n"
        "        this._placeShowAppsIcon()\n\n"
        "        // Ensure the next and previous icon are visible when moving the icon\n"
        "        // (I assume there's room for both of them)\n"
        "        if (targetBoxIndex > 1)\n"
        "          Utils.ensureActorVisibleInScrollView(\n"
        "            this._scrollView,\n"
        "            this._box.get_children()[targetBoxIndex - 1],\n"
        "            this._scrollView._dtpFadeSize,\n"
        "          )\n"
        "        if (targetBoxIndex < this._box.get_children().length - 1)\n"
        "          Utils.ensureActorVisibleInScrollView(\n"
        "            this._scrollView,\n"
        "            this._box.get_children()[targetBoxIndex + 1],\n"
        "            this._scrollView._dtpFadeSize,\n"
        "          )\n",
    )
    replace(
        taskbar,
        "  // Draggable target interface\n"
        "  acceptDrop(source) {\n",
        "  // Draggable target interface\n"
        "  acceptDrop(source) {\n"
        "    if (source._isShowAppsIcon) {\n"
        "      if (!this._dragInfo || !this._box.contains(source)) return false\n\n"
        "      let items = this._getDockItems()\n"
        "      let newIndex = items.indexOf(source)\n"
        "      if (newIndex < 0) return false\n\n"
        "      let appCount = this._getTaskbarIcons().length\n"
        "      let stored = newIndex >= appCount ? -1 : newIndex\n"
        "      if (SETTINGS.is_writable('atolye-show-apps-index'))\n"
        "        SETTINGS.set_int('atolye-show-apps-index', stored)\n\n"
        "      return true\n"
        "    }\n\n",
    )


def merge_top_bar(target):
    """Üst çubuğu panelin içine alan düzen: çubuğun solu uygulamalarla tek grup olur, sağı sağda.

    Kullanıcının uzunluk, öğe sırası ve “üst çubuğu koru” ayarlarına dokunulmaz; birleştirme
    kapatılınca panel eski düzenine kendiliğinden döner.
    """
    settings, panel = target / "panelSettings.js", target / "panel.js"
    manager = target / "panelManager.js"
    replace(settings, "export function getPanelElementPositions(settings, monitorIndex) {",
            "export function isMerged(settings) {\n"
            "  return settings.get_boolean('atolye-merged')\n"
            "}\n\n"
            "export function keepTopPanel(settings) {\n"
            "  return !isMerged(settings) && settings.get_boolean('stockgs-keep-top-panel')\n"
            "}\n\n"
            "// Uygulama ızgarası ve masaüstü düğmelerinin görünürlüğü kullanıcının ayarıdır.\n"
            "export function getMergedPositions(settings, monitorIndex, appsButton, row) {\n"
            "  const saved = getPanelElementPositions(settings, monitorIndex)\n"
            "  const shown = (element) =>\n"
            "    saved.find((pos) => pos.element == element)?.visible ?? true\n"
            "  const group = {\n"
            "    left: Pos.STACKED_TL,\n"
            "    center: Pos.CENTERED_MONITOR,\n"
            "    right: Pos.STACKED_BR,\n"
            "  }[settings.get_string('atolye-group-position')]\n\n"
            "  return [\n"
            "    [Pos.ROW_BOX, row == 'left', Pos.STACKED_TL],\n"
            "    [Pos.LEFT_BOX, true, group],\n"
            "    [Pos.SHOW_APPS_BTN, appsButton && shown(Pos.SHOW_APPS_BTN), group],\n"
            "    [Pos.TASKBAR, true, group],\n"
            "    [Pos.CENTER_BOX, true, group],\n"
            "    [Pos.ROW_BOX, row == 'right', Pos.STACKED_BR],\n"
            "    [Pos.RIGHT_BOX, true, Pos.STACKED_BR],\n"
            "    [Pos.DESKTOP_BTN, shown(Pos.DESKTOP_BTN), Pos.STACKED_BR],\n"
            "  ]\n"
            "    .filter(([element, visible]) => visible || element != Pos.ROW_BOX)\n"
            "    .map(([element, visible, position]) => ({ element, visible, position }))\n"
            "}\n\n"
            "export function getPanelElementPositions(settings, monitorIndex) {")
    for path in (panel, manager):
        text = path.read_text(encoding="utf-8")
        text, count = re.subn(r"SETTINGS\.get_boolean\('stockgs-keep-top-panel'\)",
                              "PanelSettings.keepTopPanel(SETTINGS)", text)
        if count != 2:
            raise SystemExit(f"{path}: üst çubuk ayarı {count} kez bulundu")
        path.write_text(text, encoding="utf-8")
    replace(panel, "      this._sessionStyle = null\n",
            "      this.isMerged = !isStandalone && PanelSettings.isMerged(SETTINGS)\n"
            "      this._sessionStyle = null\n")
    # Saat ve sistem menüsü çubuktaki kutularında kalır; böylece sıraları ve araları korunur.
    replace(panel, "        ;['activities', systemMenuInfo.name, 'dateMenu'].forEach((b) => {",
            "        if (this.isMerged) {\n"
            "          this._moveClock('_centerBox', '_rightBox')\n"
            "          this.rowBox = new St.BoxLayout({ name: 'panelRow' })\n"
            "          this.panel.add_child(this.rowBox)\n"
            "        }\n"
            "        else ['activities', systemMenuInfo.name, 'dateMenu'].forEach((b) => {")
    replace(panel, "        if (!Main.sessionMode.isLocked) {\n",
            "        if (this.isMerged) {\n"
            "          this.rowBox.get_children().forEach((child) => {\n"
            "            this.rowBox.remove_child(child)\n"
            "            Main.panel._leftBox.add_child(child)\n"
            "          })\n"
            "          this.rowBox.destroy()\n"
            "          this.rowBox = null\n"
            "          if (!Main.sessionMode.isLocked)\n"
            "            this._moveClock('_rightBox', '_centerBox')\n"
            "        } else if (!Main.sessionMode.isLocked) {\n")
    replace(panel, "    handleDragOver(source) {",
            "    // Ortada uygulamalar durduğu için saat sağdaki simgelerin başına geçer.\n"
            "    _moveClock(from, to) {\n"
            "      let clock = this.statusArea.dateMenu.container\n\n"
            "      if (clock.get_parent() != Main.panel[from]) return\n\n"
            "      Main.panel[from].remove_child(clock)\n"
            "      Main.panel[to].insert_child_at_index(clock, 0)\n"
            "    }\n\n"
            "    getElementPositions() {\n"
            "      let index = this.monitor.index\n\n"
            "      // startShown: Mac düzeninin başlat düğmesi solda görünüyor. rowPosition: kullanıcı,\n"
            "      // arama, ayarlar ve kapatma uygulamalardan ayrı, solda ya da sağda duruyor.\n"
            "      return this.isMerged\n"
            "        ? PanelSettings.getMergedPositions(\n"
            "            SETTINGS,\n"
            "            index,\n"
            "            !this.startShown,\n"
            "            this.rowPosition,\n"
            "          )\n"
            "        : PanelSettings.getPanelElementPositions(SETTINGS, index)\n"
            "    }\n\n"
            "    handleDragOver(source) {")
    replace(panel, "      let panelPositions = PanelSettings.getPanelElementPositions(\n"
            "        SETTINGS,\n        this.monitor.index,\n      )\n",
            "      let panelPositions = this.getElementPositions()\n")
    replace(target / "panelPositions.js", "export const LEFT_BOX = 'leftBox'\n",
            "export const LEFT_BOX = 'leftBox'\nexport const ROW_BOX = 'atolyeRowBox'\n")
    replace(target / "panelPositions.js",
            "export const defaults = [\n"
            "  { element: SHOW_APPS_BTN, visible: true, position: STACKED_TL },\n"
            "  { element: ACTIVITIES_BTN, visible: false, position: STACKED_TL },\n"
            "  { element: LEFT_BOX, visible: true, position: STACKED_TL },\n"
            "  { element: TASKBAR, visible: true, position: STACKED_TL },\n"
            "  { element: CENTER_BOX, visible: true, position: STACKED_BR },\n"
            "  { element: RIGHT_BOX, visible: true, position: STACKED_BR },\n"
            "  { element: DATE_MENU, visible: true, position: STACKED_BR },\n"
            "  { element: SYSTEM_MENU, visible: true, position: STACKED_BR },\n"
            "  { element: DESKTOP_BTN, visible: true, position: STACKED_BR },\n"
            "]\n",
            "export const defaults = [\n"
            "  { element: SHOW_APPS_BTN, visible: true, position: STACKED_TL },\n"
            "  { element: ACTIVITIES_BTN, visible: false, position: STACKED_TL },\n"
            "  { element: LEFT_BOX, visible: false, position: STACKED_TL },\n"
            "  { element: TASKBAR, visible: true, position: STACKED_TL },\n"
            "  { element: CENTER_BOX, visible: false, position: STACKED_BR },\n"
            "  { element: RIGHT_BOX, visible: true, position: STACKED_BR },\n"
            "  { element: DATE_MENU, visible: false, position: STACKED_BR },\n"
            "  { element: SYSTEM_MENU, visible: false, position: STACKED_BR },\n"
            "  { element: DESKTOP_BTN, visible: false, position: STACKED_BR },\n"
            "]\n")
    replace(settings,
            "  return getMonitorSetting(settings, 'panel-lengths', monitorIndex, 100)\n",
            "  return getMonitorSetting(settings, 'panel-lengths', monitorIndex, -1)\n")
    replace(panel, "      setMap(Pos.LEFT_BOX, this._leftBox)\n",
            "      setMap(Pos.LEFT_BOX, this._leftBox)\n"
            "      setMap(Pos.ROW_BOX, this.rowBox)\n")
    # Yer kalmayınca önce arama kutusu daralır; o da yetmezse uygulamalar kayar.
    replace(panel, "      if (this.geom.dynamic && this._elementGroups.length == 1) {",
            "      if (this.isMerged && this.search?.mapped) {\n"
            "        let group = this._elementGroups.find((g) =>\n"
            "          g.elements.some((e) => e.actor.contains(this.search)),\n"
            "        )\n"
            "        let needed = this._elementGroups.reduce((sum, g) => sum + g.size, 0)\n"
            "        let [minimum, natural] = this.search.get_preferred_width(-1)\n"
            "        let excess = Math.min(\n"
            "          needed - (varSize - this.geom.varPadding * 2),\n"
            "          natural - minimum,\n"
            "        )\n\n"
            "        if (group && excess > 0) {\n"
            "          group.elements.find((e) =>\n"
            "            e.actor.contains(this.search),\n"
            "          ).natSize -= excess\n"
            "          assignGroupSize(group, true)\n"
            "        }\n"
            "      }\n\n"
            "      if (this.geom.dynamic && this._elementGroups.length == 1) {")
    replace(target / "taskbar.js",
            "      let panelElementPositions = PanelSettings.getPanelElementPositions(\n"
            "        SETTINGS,\n        this._dtpPanel.monitor.index,\n      )\n",
            "      let panelElementPositions = this._dtpPanel.getElementPositions()\n")
    replace(panel, "      let panelLength = PanelSettings.getPanelLength(\n"
            "        SETTINGS,\n        this.monitor.index,\n      )\n",
            "      let panelLength = this.isMerged\n        ? 100\n"
            "        : PanelSettings.getPanelLength(SETTINGS, this.monitor.index)\n")
    # Birleşik düzen yataydır; soldaki ya da sağdaki panel alta alınır.
    replace(panel, "      if (position == Pos.TOP) {\n        return St.Side.TOP\n"
            "      } else if (position == Pos.RIGHT) {",
            "      if (position == Pos.TOP) {\n        return St.Side.TOP\n"
            "      } else if (this.isMerged) {\n        return St.Side.BOTTOM\n"
            "      } else if (position == Pos.RIGHT) {")
    # Ortadaki grup, iki yanda eşit boşluk kalmıyorsa uygulamaları kırpmak yerine boş yana kayar.
    replace(panel, "          if (group.isCentered) {\n            availableSize -= Math.max",
            "          group.tlSize = tlSize\n          group.brSize = brSize\n\n"
            "          if (group.isCentered && !this.isMerged) {\n            availableSize -= Math.max")
    replace(panel, "          startPosition = tlLimit + (brLimit - tlLimit - group.size) * 0.5\n",
            "          startPosition = tlLimit + (brLimit - tlLimit - group.size) * 0.5\n\n"
            "          if (this.isMerged && group.expandableIndex >= 0)\n"
            "            startPosition = Math.max(\n"
            "              Math.min(startPosition, brLimit - group.brSize - group.size),\n"
            "              tlLimit + group.tlSize,\n"
            "            )\n")
    replace(manager, "        'changed::panel-element-positions',\n        () => {\n",
            "        ['changed::panel-element-positions', 'changed::atolye-group-position'],\n"
            "        () => {\n")
    replace(manager, "          'changed::stockgs-keep-top-panel',\n",
            "          'changed::stockgs-keep-top-panel',\n          'changed::atolye-merged',\n")
    # Birleştirme oturum içinde de açılabilir; stil koruması o zaman da kurulup kalkmalı.
    guard_style = ("    if (!keepGsTopPanel)\n      Object.defineProperty(Main.panel, 'style', {\n"
                   "        configurable: true,\n        set() {},\n      })\n")
    replace(manager, "    // keep GS overview.js from blowing away custom panel styles\n" + guard_style, "")
    replace(manager, "    if (reset) return\n\n    this.notificationsMonitor = new",
            "    // keep GS overview.js from blowing away custom panel styles\n"
            "    delete Main.panel.style\n" + guard_style +
            "\n    if (reset) return\n\n    this.notificationsMonitor = new")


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
