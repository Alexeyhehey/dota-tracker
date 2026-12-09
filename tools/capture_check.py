"""Ручная проверка съёмки полосы драфта без чужих оверлеев (только для разработки, в клиент не входит).

Открывает окно с заголовком «Dota 2» (tk, верх залит полосами известных цветов), кладёт поверх полосы
НЕПРОЗРАЧНОЕ окно «поверх всех» и слоёное прозрачное окно с яркой заливкой, снимает capture_topbar() и проверяет,
что в снимке исходные цвета, а не оверлеи. Потом то же для GPU-окна (Chrome в режиме приложения со своим временным
профилем), замеры времени PrintWindow (всё окно и только полоса) и проверка утечки GDI/USER-дескрипторов на 1000 снимках.

    python tools/capture_check.py            # всё
    python tools/capture_check.py --no-gpu   # без Chrome

Dota и Steam не нужны. Все окна закрываются в конце.
"""
import argparse
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tracker"))
import screen_draft as sd  # noqa: E402

BANDS = ["#d02020", "#20a040", "#2040d0", "#e0c020", "#20c0c0", "#a030b0", "#f08030", "#606060", "#ffffff", "#103050"]
OPAQUE = (255, 0, 255)      # непрозрачный оверлей «поверх всех»
LAYERED = (0, 255, 0)       # слоёный прозрачный оверлей (как Discord/NVIDIA)
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
user32.GetParent.argtypes = [ctypes.c_void_p]
user32.GetParent.restype = ctypes.c_void_p
kernel32.GetCurrentProcess.restype = ctypes.c_void_p
user32.GetGuiResources.argtypes = [ctypes.c_void_p, ctypes.c_uint]


def rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def near(a, b, tolerance=12):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


def pixel(image, x, y):
    i = (y * image.width + x) * 3
    return tuple(image.rgb[i:i + 3])


def gui_handles():
    process = kernel32.GetCurrentProcess()
    return user32.GetGuiResources(process, 0), user32.GetGuiResources(process, 1)  # GDI, USER


def pump(root, seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.02)


def client_box(hwnd):
    _u, _g, RECT, POINT, _i = sd._gdi()
    rect, origin = RECT(), POINT(0, 0)
    user32.GetClientRect(ctypes.c_void_p(hwnd), ctypes.byref(rect))
    user32.ClientToScreen(ctypes.c_void_p(hwnd), ctypes.byref(origin))
    return origin.x, origin.y, rect.right, rect.bottom


def overlays(root, hwnd):
    """Над полосой окна hwnd: слева непрозрачное окно «поверх всех», справа — слоёное прозрачное, сквозь клики."""
    x, y, w, h = client_box(hwnd)
    strip = round(h * sd.TOPBAR_HEIGHT)
    made = []
    for n, (color, layered) in enumerate(((OPAQUE, False), (LAYERED, True))):
        top = tk.Toplevel(root)
        top.title("оверлей %d" % n)  # иначе Toplevel наследует заголовок «Dota 2» и FindWindowW найдёт его
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        top.configure(bg="#%02x%02x%02x" % color)
        left = x + w // 10 + n * (w // 2)
        top.geometry("%dx%d+%d+%d" % (w * 3 // 10, strip, left, y))
        if layered:
            top.attributes("-alpha", 0.85)
        top.update()
        if layered:
            frame = user32.GetParent(ctypes.c_void_p(top.winfo_id())) or top.winfo_id()
            style = user32.GetWindowLongW(ctypes.c_void_p(frame), -20)
            user32.SetWindowLongW(ctypes.c_void_p(frame), -20, style | sd.WS_EX_LAYERED | sd.WS_EX_TRANSPARENT)
        made.append(top)
    pump(root)
    return made, (x + w // 10, x + w // 10 + w * 3 // 10, x + w // 10 + w // 2, x + w // 10 + w // 2 + w * 3 // 10)


def overlay_pixels(image):
    """Сколько пикселей снимка похожи на цвета оверлеев."""
    hits = 0
    for i in range(0, len(image.rgb), 3):
        px = tuple(image.rgb[i:i + 3])
        if near(px, OPAQUE, 40) or near(px, LAYERED, 40):
            hits += 1
    return hits


def with_window(hwnd):
    """Подменяет FindWindowW в screen_draft, чтобы снимать окно hwnd (для GPU-окна Chrome)."""
    real = sd._gdi()

    class Proxy:
        def __getattr__(self, name):
            return getattr(real[0], name)

        def FindWindowW(self, _cls, _title):
            return hwnd
    return mock.patch.object(sd, "_gdi", return_value=(Proxy(),) + real[1:])


def timings(hwnd, label, n=50):
    """Среднее время PrintWindow: полное окно и только полоса; BitBlt экрана той же полосы."""
    u, g, RECT, _p, BIH = sd._gdi()
    _x, _y, w, h = client_box(hwnd)
    strip = round(h * sd.TOPBAR_HEIGHT)
    out = {}
    for name, height in (("PrintWindow всё окно %dx%d" % (w, h), h), ("PrintWindow полоса %dx%d" % (w, strip), strip)):
        started = time.perf_counter()
        for _ in range(n):
            result = sd._print_window(u, g, BIH, hwnd, 0, w, height)
        out[name] = (time.perf_counter() - started) * 1000 / n
        if not isinstance(result, bytes):
            out[name + " (НЕ СНЯЛОСЬ: %s)" % result] = out.pop(name)
    print("  замер %s (среднее из %d):" % (label, n))
    for name, ms in out.items():
        print("    %-45s %.2f мс" % (name, ms))
    return out


def leak_check(hwnd_patch, n=1000):
    sd._tls.dpi_aware = True
    before = gui_handles()
    started = time.perf_counter()
    with hwnd_patch:
        for _ in range(n):
            sd.capture_topbar(sd.capture_region())
        ok_method = sd.last_capture_info().get("method")
        with mock.patch.object(sd, "_print_window", return_value="выключено для проверки"):
            for _ in range(200):
                sd.capture_topbar(sd.capture_region())
    after = gui_handles()
    print("  утечки: GDI/USER до %s, после %d снимков окна и 200 через запасной путь %s; %.2f мс на снимок; способ %s"
          % (before, n, after, (time.perf_counter() - started) * 1000 / (n + 200), ok_method))
    return after[0] - before[0] <= 2 and after[1] - before[1] <= 2


def check_tk():
    print("== tk-окно «Dota 2» (обычное GDI-окно) ==")
    root = tk.Tk()
    root.title("Dota 2")
    root.geometry("1280x720+60+60")
    canvas = tk.Canvas(root, highlightthickness=0, bg="#404040")
    canvas.pack(fill="both", expand=True)
    pump(root)
    _x, _y, w, h = client_box(int(root.wm_frame(), 16))
    band = w / len(BANDS)
    for n, color in enumerate(BANDS):
        canvas.create_rectangle(round(n * band), 0, round((n + 1) * band), round(h * 0.1), fill=color, width=0)
    pump(root)
    hwnd = user32.FindWindowW(None, "Dota 2")
    ok = True
    try:
        sd._tls.dpi_aware = True
        tops, _spans = overlays(root, hwnd)
        root.lower()  # Dota не в фокусе и под оверлеями — оконному способу это не мешает
        pump(root)
        image = sd.capture_topbar()
        info = sd.last_capture_info()
        print("  снимок:", None if image is None else (image.width, image.height), "·", info)
        if image is None:
            return False
        bad = []
        for n, color in enumerate(BANDS):
            got = pixel(image, round((n + 0.5) * band), image.height // 2)
            if not near(got, rgb(color)):
                bad.append((n, color, got))
        hits = overlay_pixels(image)
        print("  полосы цветов: %s · пикселей цвета оверлеев: %d" % ("все верны" if not bad else "НЕВЕРНО %s" % bad, hits))
        ok = not bad and hits == 0 and info.get("method") == "окно (PrintWindow)"
        with mock.patch.object(sd, "_print_window", return_value="выключено для проверки"):
            sd.capture_topbar()
        print("  для сравнения прежний путь через экран:", sd.last_capture_info().get("failed") or "снял (?)")
        timings(hwnd, "tk-окно")
        ok = leak_check(mock.patch.object(sd, "_gdi", wraps=sd._gdi)) and ok
        for top in tops:
            top.destroy()
    finally:
        root.destroy()
    return ok


def check_gpu():
    print("== GPU-окно (Chrome, режим приложения, временный профиль) ==")
    if not os.path.isfile(CHROME):
        print("  Chrome не найден — пропуск")
        return True
    folder = tempfile.mkdtemp(prefix="capture_check_")
    page = os.path.join(folder, "page.html")
    cells = "".join('<div style="flex:1;background:%s"></div>' % c for c in BANDS)
    with open(page, "w", encoding="utf-8") as f:
        f.write('<!doctype html><title>Dota 2</title><body style="margin:0;background:#404040">'
                '<div style="display:flex;height:100vh">%s</div>'
                '<canvas id=c width=64 height=64 style="position:fixed;bottom:0"></canvas>'
                '<script>document.getElementById("c").getContext("webgl")</script>' % cells)
    proc = subprocess.Popen([CHROME, "--user-data-dir=" + os.path.join(folder, "profile"), "--no-first-run",
                             "--no-default-browser-check", "--disable-extensions", "--window-position=80,80",
                             "--window-size=1280,720", "--app=file:///" + page.replace("\\", "/")])
    root = tk.Tk()
    root.withdraw()
    ok = True
    try:
        hwnd = None
        for _ in range(100):
            found = []

            @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            def each(h, _):
                text = ctypes.create_unicode_buffer(64)
                cls = ctypes.create_unicode_buffer(64)
                user32.GetWindowTextW(ctypes.c_void_p(h), text, 64)
                user32.GetClassNameW(ctypes.c_void_p(h), cls, 64)
                if text.value == "Dota 2" and cls.value == "Chrome_WidgetWin_1" and user32.IsWindowVisible(ctypes.c_void_p(h)):
                    found.append(h)
                return True
            user32.EnumWindows(each, None)
            if found:
                hwnd = found[0]
                break
            time.sleep(0.1)
        if not hwnd:
            print("  окно Chrome не появилось — пропуск")
            return True
        pump(root, 1.5)
        patch = with_window(hwnd)
        sd._tls.dpi_aware = True
        with patch:
            baseline = sd.capture_topbar()
        tops, _spans = overlays(root, hwnd)
        with patch:
            image = sd.capture_topbar()
        info = sd.last_capture_info()
        print("  снимок:", None if image is None else (image.width, image.height), "·", info)
        if image is None or baseline is None:
            return False
        same = sum(1 for a, b in zip(image.rgb, baseline.rgb) if abs(a - b) > 12)
        hits = overlay_pixels(image)
        print("  отличие от снимка без оверлеев: %d байт из %d · пикселей цвета оверлеев: %d"
              % (same, len(image.rgb), hits))
        ok = same == 0 and hits == 0 and info.get("method") == "окно (PrintWindow)"
        timings(hwnd, "Chrome")
        ok = leak_check(with_window(hwnd)) and ok
        for top in tops:
            top.destroy()
    finally:
        root.destroy()
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        time.sleep(1)  # дочерние процессы Chrome отпускают профиль не сразу
        shutil.rmtree(folder, ignore_errors=True)
    return ok


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--no-gpu", action="store_true", help="не проверять GPU-окно Chrome")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # как Dota: окно знает о масштабе, координаты физические
    results = {"tk": check_tk()}
    if not args.no_gpu:
        results["gpu"] = check_gpu()
    print("ИТОГ:", ", ".join("%s %s" % (k, "ОК" if v else "ПРОВАЛ") for k, v in results.items()))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
