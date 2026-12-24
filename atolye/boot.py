"""Açılış ekranının yönetici yetkisiyle yapılan işleri.

Bu modül root olarak çalışır; gi ya da kullanıcı ayarlarına bağlı hiçbir şey içe aktarmaz.
Yalnızca kendi dosyalarını yazar, /etc/default/grub gibi dosyalara dokunmaz. Bir adım
başarısız olursa önceki duruma döner.
"""

import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path("/")
THEME = "atolye"
MAX_FRAMES = 200
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 40 * 1024 * 1024
MAX_SIDE = 2000

GRUB_DEFAULTS = "etc/default/grub.d/atolye.cfg"
GRUB_SCRIPT = "etc/grub.d/45_atolye"
GRUB_CFG = "boot/grub/grub.cfg"
GRUB_ENV = "boot/grub/grubenv"
THEME_DIR = f"usr/share/plymouth/themes/{THEME}"
PLYMOUTH_CONF = "etc/plymouth/plymouthd.conf"
STATE = "var/lib/atolye/boot.json"


class BootError(Exception):
    pass


def _path(name):
    return ROOT / name


# Yetki gerektirmeyen durum bilgisi (arayüz kullanır)

def grub_available():
    return _path("etc/default/grub").exists() and _path("etc/grub.d").is_dir()


def grub_hidden():
    return _path(GRUB_SCRIPT).exists()


def other_systems():
    """grub.cfg içinde başka işletim sistemi var mı; okunamıyorsa None."""
    try:
        return "osprober-" in _path(GRUB_CFG).read_text(errors="replace")
    except OSError:
        return None


def configured_theme():
    try:
        text = _path(PLYMOUTH_CONF).read_text(errors="replace")
    except OSError:
        return None
    match = re.search(r"^\s*Theme\s*=\s*(\S+)", text, re.MULTILINE)
    return match.group(1) if match else None


def theme_installed():
    return configured_theme() == THEME and _path(THEME_DIR).is_dir()


# GRUB

DEFAULTS_TEXT = """\
# Atölye tarafından yazıldı. Açılış animasyonu için gereken çekirdek seçenekleri.
for atolye_word in quiet splash vt.global_cursor_default=0; do
  case " $GRUB_CMDLINE_LINUX_DEFAULT " in
    *" $atolye_word "*) ;;
    *) GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT $atolye_word" ;;
  esac
done
unset atolye_word
"""

# Menü gizliyken arka plan resmi de görünmemeli. "keep", çekirdeğe geçerken ekranın
# metin kipine dönmesini ve eski satırların belirmesini önler.
HIDDEN_TEXT = """\
GRUB_BACKGROUND=
: "${GRUB_GFXPAYLOAD_LINUX:=keep}"
"""


def grub_script(wait):
    """GRUB menüsünü gizleyen /etc/grub.d betiği.

    Menü üç durumda yine görünür: kullanıcı istediğinde, önceki açılış
    tamamlanmadığında ve bekleme süresinde Esc'e basıldığında.
    """
    return f"""\
#!/bin/sh
# Atölye tarafından yazıldı: GRUB menüsünü gizler.
set -e
wait={int(wait)}
grubdir="${{GRUB_PREFIX:-/boot/grub}}"
writable=1
# GRUB bu ortamlarda grubenv dosyasına yazamaz.
for item in $(grub-probe --target=abstraction "$grubdir"); do
  case "$item" in diskfilter|lvm) writable=0 ;; esac
done
case "$(grub-probe --target=fs "$grubdir" || true)" in
  ""|btrfs|cpiofs|newc|odc|romfs|squash4|tarfs|zfs|f2fs) writable=0 ;;
esac
# Kurtarma kaydı tutulamıyorsa Esc için her zaman süre bırakılır.
if [ "$writable" = 0 ] && [ "$wait" = 0 ]; then wait=1; fi

cat << EOF
set atolye_show=
if [ "\\${{atolye_menu}}" = 1 ]; then
  set atolye_show=1
fi
if [ "\\${{atolye_boot}}" = pending ]; then
  set atolye_show=1
fi
EOF
if [ "$writable" = 1 ]; then
  cat << EOF
if [ "\\${{atolye_menu}}" = 1 ]; then
  set atolye_menu=
  save_env atolye_menu
fi
if [ -n "\\${{have_grubenv}}" ]; then
  set atolye_boot=pending
  save_env atolye_boot
fi
EOF
fi
cat << EOF
if [ -z "\\${{atolye_show}}" ]; then
  if keystatus --shift; then
    set atolye_show=1
  fi
fi
EOF
if [ "$wait" != 0 ]; then
  cat << EOF
if [ -z "\\${{atolye_show}}" ]; then
  if sleep --interruptible $wait; then true; else
    set atolye_show=1
  fi
fi
EOF
fi
cat << EOF
set timeout_style=menu
if [ -n "\\${{atolye_show}}" ]; then
  set timeout=30
else
  set timeout=0
  # "Loading Linux" satırları siyah üzerine siyah yazılır.
  set menu_color_normal=light-gray/black
  set menu_color_highlight=black/light-gray
  set color_normal=black/black
  clear
fi
EOF
"""


def _run(*argv):
    print("$ " + " ".join(argv), flush=True)
    try:
        code = subprocess.run(argv, stdin=subprocess.DEVNULL).returncode
    except OSError as error:
        raise BootError(f"{argv[0]} çalıştırılamadı: {error.strerror}") from error
    if code:
        raise BootError(f"{argv[0]} başarısız oldu (çıkış kodu {code})")


def _write(path, data, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.atolye")
    temporary.write_bytes(data)
    temporary.chmod(mode)
    temporary.replace(path)


def _configure_grub(files):
    """files: yol -> (içerik ya da None, kip). grub.cfg'yi yeniler, olmazsa geri alır."""
    if not grub_available():
        raise BootError("Bu bilgisayar GRUB kullanmıyor.")
    config = _path(GRUB_CFG)
    saved = {}
    for path in [_path(name) for name in files] + [config]:
        saved[path] = (path.read_bytes(), stat.S_IMODE(path.stat().st_mode)) \
            if path.exists() else None
    try:
        for name, (data, mode) in files.items():
            if data is None:
                _path(name).unlink(missing_ok=True)
            else:
                _write(_path(name), data.encode(), mode)
        _run("grub-mkconfig", "-o", str(config))
        _run("grub-script-check", str(config))
    except (BootError, OSError):
        for path, old in saved.items():
            if old is None:
                path.unlink(missing_ok=True)
            else:
                _write(path, *old)
        print("Değişiklik geri alındı, GRUB ayarları önceki halinde.", flush=True)
        raise


def _defaults(theme, hidden):
    text = (DEFAULTS_TEXT if theme or hidden else "") + (HIDDEN_TEXT if hidden else "")
    return {GRUB_DEFAULTS: (text or None, 0o644)}


def _set_env(*change):
    _run("grub-editenv", str(_path(GRUB_ENV)), *change)


def hide_grub(wait):
    if wait not in (0, 1, 2, 3):
        raise BootError("Bekleme süresi 0 ile 3 saniye arasında olmalı.")
    if not _path(GRUB_ENV).exists():
        _run("grub-editenv", str(_path(GRUB_ENV)), "create")
    _set_env("unset", "atolye_boot", "atolye_menu")
    _configure_grub({**_defaults(theme_installed(), True), GRUB_SCRIPT: (grub_script(wait), 0o755)})


def show_grub():
    _configure_grub({**_defaults(theme_installed(), False), GRUB_SCRIPT: (None, 0)})
    if _path(GRUB_ENV).exists():
        _set_env("unset", "atolye_boot", "atolye_menu")


def menu_once():
    if not grub_hidden():
        raise BootError("GRUB menüsü zaten gizli değil.")
    _set_env("set", "atolye_menu=1")


# Plymouth teması

def _read_source(folder, name):
    """Kullanıcının klasöründeki dosyayı bağlantı izlemeden, boyut sınırıyla okur."""
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    except OSError as error:
        raise BootError(f"{name} okunamadı") from error
    with os.fdopen(handle, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
            raise BootError(f"{name} geçerli bir dosya değil ya da çok büyük")
        return file.read(MAX_FILE + 1)


def _check_png(name, data):
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise BootError(f"{name} bir PNG resmi değil")
    width, height = struct.unpack(">II", data[16:24])
    if not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE):
        raise BootError(f"{name} çok büyük")


def load_design(source):
    """(tema bilgisi, dosya adı -> içerik). Değerler denetlenir, betik burada üretilir."""
    try:
        folder = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise BootError("Animasyon klasörü okunamadı") from error
    try:
        try:
            raw = json.loads(_read_source(folder, "theme.json"))
            design = {
                "frames": int(raw["frames"]), "ticks": int(raw["ticks"]),
                "background": [min(1.0, max(0.0, float(c))) for c in raw["background"]],
                "logo": bool(raw["logo"]),
            }
        except (ValueError, KeyError, TypeError) as error:
            raise BootError("Animasyon bilgisi bozuk") from error
        if not 1 <= design["frames"] <= MAX_FRAMES or not 1 <= design["ticks"] <= 50 \
                or len(design["background"]) != 3:
            raise BootError("Animasyon bilgisi geçersiz")
        names = [f"frame-{i}.png" for i in range(design["frames"])]
        names += ["entry.png", "bullet.png"] + (["logo.png"] if design["logo"] else [])
        files, total = {}, 0
        for name in names:
            files[name] = _read_source(folder, name)
            _check_png(name, files[name])
            total += len(files[name])
            if total > MAX_TOTAL:
                raise BootError("Animasyon çok büyük")
        return design, files
    finally:
        os.close(folder)


def plymouth_script(design):
    red, green, blue = design["background"]
    light = 0.299 * red + 0.587 * green + 0.114 * blue < 0.5
    text = "1, 1, 1" if light else "0, 0, 0"
    logo = 'logo.image = Image("logo.png");' if design["logo"] else "logo.image = 0;"
    return f"""\
# Atölye tarafından üretildi.
Window.SetBackgroundTopColor({red:.4f}, {green:.4f}, {blue:.4f});
Window.SetBackgroundBottomColor({red:.4f}, {green:.4f}, {blue:.4f});

frame_count = {design["frames"]};
ticks = {design["ticks"]};
for (i = 0; i < frame_count; i++)
  frames[i] = Image("frame-" + i + ".png");

screen.x = Window.GetX() + Window.GetWidth() / 2;
screen.y = Window.GetY() + Window.GetHeight() / 2;
screen.bottom = Window.GetY() + Window.GetHeight();

# Logo ve animasyon birlikte ortalanır.
{logo}
frame_height = frames[0].GetHeight();
top = screen.y - frame_height / 2;
if (logo.image)
  {{
    gap = {LOGO_GAP};
    top = screen.y - (logo.image.GetHeight() + gap + frame_height) / 2;
    logo.sprite = Sprite(logo.image);
    logo.sprite.SetPosition(Math.Int(screen.x - logo.image.GetWidth() / 2), Math.Int(top), 1);
    top += logo.image.GetHeight() + gap;
  }}
animation = Sprite(frames[0]);
animation.SetPosition(Math.Int(screen.x - frames[0].GetWidth() / 2), Math.Int(top), 2);

tick = 0;
fun refresh ()
  {{
    global.tick++;
    animation.SetImage(frames[Math.Int(global.tick / ticks) % frame_count]);
  }}
Plymouth.SetRefreshFunction(refresh);

# Şifreli disk parolası ve diğer sorular
entry.image = Image("entry.png");
entry.sprite = Sprite(entry.image);
entry.x = Math.Int(screen.x - entry.image.GetWidth() / 2);
entry.y = Math.Int(screen.bottom - Window.GetHeight() * 0.14);
entry.sprite.SetPosition(entry.x, entry.y, 10);
entry.sprite.SetOpacity(0);
prompt_sprite = Sprite();
answer_sprite = Sprite();
bullet_image = Image("bullet.png");
max_bullets = 20;
for (i = 0; i < max_bullets; i++)
  {{
    bullets[i] = Sprite(bullet_image);
    bullets[i].SetPosition(entry.x + 12 + i * (bullet_image.GetWidth() + 4),
      Math.Int(entry.y + entry.image.GetHeight() / 2 - bullet_image.GetHeight() / 2), 11);
    bullets[i].SetOpacity(0);
  }}

fun show_entry (prompt, count)
  {{
    entry.sprite.SetOpacity(1);
    image = Image.Text(prompt, {text});
    if (image)
      {{
        prompt_sprite.SetImage(image);
        prompt_sprite.SetPosition(Math.Int(screen.x - image.GetWidth() / 2),
          entry.y - image.GetHeight() - 12, 11);
        prompt_sprite.SetOpacity(1);
      }}
    for (i = 0; i < max_bullets; i++)
      {{
        if (i < count) bullets[i].SetOpacity(1);
        else bullets[i].SetOpacity(0);
      }}
  }}

fun password (prompt, count)
  {{
    answer_sprite.SetOpacity(0);
    show_entry(prompt, count);
  }}

fun question (prompt, answer)
  {{
    show_entry(prompt, 0);
    image = Image.Text(answer, 0, 0, 0);
    if (image)
      {{
        answer_sprite.SetImage(image);
        answer_sprite.SetPosition(entry.x + 12,
          Math.Int(entry.y + entry.image.GetHeight() / 2 - image.GetHeight() / 2), 11);
        answer_sprite.SetOpacity(1);
      }}
  }}

fun normal ()
  {{
    entry.sprite.SetOpacity(0);
    prompt_sprite.SetOpacity(0);
    answer_sprite.SetOpacity(0);
    for (i = 0; i < max_bullets; i++)
      bullets[i].SetOpacity(0);
  }}

Plymouth.SetDisplayPasswordFunction(password);
Plymouth.SetDisplayQuestionFunction(question);
Plymouth.SetDisplayNormalFunction(normal);

# Disk denetimi gibi sistem iletileri
message_sprite = Sprite();
fun message (text)
  {{
    image = Image.Text(text, {text});
    if (image)
      {{
        message_sprite.SetImage(image);
        message_sprite.SetPosition(Math.Int(screen.x - image.GetWidth() / 2),
          Math.Int(screen.bottom - image.GetHeight() * 2), 11);
        message_sprite.SetOpacity(1);
      }}
  }}
fun hide_message (text)
  {{
    message_sprite.SetOpacity(0);
  }}
Plymouth.SetDisplayMessageFunction(message);
Plymouth.SetHideMessageFunction(hide_message);
"""


LOGO_GAP = 48


def _read_state():
    try:
        return json.loads(_path(STATE).read_text())
    except (OSError, ValueError):
        return {}


def _check_boot_space(extra):
    images = [p.stat().st_size for p in _path("boot").glob("initrd.img-*")]
    # Yeni initrd, eskisi silinmeden yazılır.
    needed = max(images, default=60 * 1024 * 1024) + extra + 10 * 1024 * 1024
    if shutil.disk_usage(_path("boot")).free < needed:
        raise BootError(f"/boot bölümünde yer yok; en az {needed // 1024 // 1024} MB boş olmalı.")


def _select_theme(name):
    if name:
        _run("plymouth-set-default-theme", name)
    else:
        _run("plymouth-set-default-theme", "--reset")


def install_theme(source):
    for tool in ("plymouth-set-default-theme", "update-initramfs"):
        if not shutil.which(tool):
            raise BootError(f"{tool} bulunamadı. Plymouth kurulu mu?")
    design, files = load_design(source)
    _check_boot_space(sum(map(len, files.values())))
    target, state = _path(THEME_DIR), _read_state()
    current = configured_theme()
    if current != THEME:
        state = {"previous_theme": current}
        _write(_path(STATE), json.dumps(state).encode())
    previous = state.get("previous_theme")

    new, old = target.with_name(THEME + ".new"), target.with_name(THEME + ".old")
    for folder in (new, old):
        shutil.rmtree(folder, ignore_errors=True)
    new.mkdir(mode=0o755, parents=True)
    for name, data in files.items():
        (new / name).write_bytes(data)
    (new / f"{THEME}.script").write_text(plymouth_script(design), encoding="utf-8")
    (new / f"{THEME}.plymouth").write_text(
        "[Plymouth Theme]\nName=Atölye\nDescription=Atölye ile oluşturuldu\n"
        f"ModuleName=script\n\n[script]\nImageDir=/{THEME_DIR}\n"
        f"ScriptFile=/{THEME_DIR}/{THEME}.script\n", encoding="utf-8")
    if target.exists():
        target.rename(old)
    new.rename(target)
    try:
        _select_theme(THEME)
        _run("update-initramfs", "-u")
        if grub_available():
            _configure_grub(_defaults(True, grub_hidden()))
        else:
            print("GRUB bulunamadı: çekirdek seçeneklerine “splash” eklemeniz gerekir.")
    except (BootError, OSError):
        shutil.rmtree(target, ignore_errors=True)
        if old.exists():
            old.rename(target)
        else:
            _select_theme(previous)
        print("Animasyon geri alındı.", flush=True)
        raise
    shutil.rmtree(old, ignore_errors=True)


def remove_theme():
    previous = _read_state().get("previous_theme")
    if previous and not _path(f"usr/share/plymouth/themes/{previous}").is_dir():
        previous = None
    if configured_theme() == THEME:
        _select_theme(previous)
    shutil.rmtree(_path(THEME_DIR), ignore_errors=True)
    _path(STATE).unlink(missing_ok=True)
    _run("update-initramfs", "-u")
    if grub_available():
        _configure_grub(_defaults(False, grub_hidden()))


def reset():
    """Paket kaldırılırken her şeyi eski haline getirir."""
    if _path(THEME_DIR).is_dir() or configured_theme() == THEME:
        remove_theme()
    if grub_available() and (grub_hidden() or _path(GRUB_DEFAULTS).exists()):
        show_grub()


def main(argv):
    try:
        if os.geteuid() != 0:
            raise BootError("Bu komut yönetici yetkisi gerektirir.")
        os.umask(0o022)
        match argv:
            case ["install-theme", source]:
                install_theme(source)
            case ["remove-theme"]:
                remove_theme()
            case ["hide-grub", wait] if wait.isdecimal():
                hide_grub(int(wait))
            case ["show-grub"]:
                show_grub()
            case ["menu-once"]:
                menu_once()
            case ["reset"]:
                reset()
            case _:
                raise BootError("Bilinmeyen komut")
    except (BootError, OSError) as error:
        print(f"Hata: {error}", file=sys.stderr)
        return 1
    print("Tamam.")
    return 0
