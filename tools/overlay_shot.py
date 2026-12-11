"""Снимки оверлея и окна клиента в PNG без рабочего стола: настоящие OverlayWindow и Panel рисуют на холсте Tk,
а этот скрипт переносит объекты холста в картинку. Раскладку, переносы строк и размеры считает сам Tk; шрифт —
Segoe UI из Windows, иконки — те же файлы с CDN Valve, что в игре. Нужен Pillow (только для разработки, в клиент
не входит).

    python tools/overlay_shot.py <папка> [--font 12] [--only часть-имени] [--lang ru|en|both]

Оверлей: выбор героев, стратегия с пятью врагами, стратегия с портретами под счётчиком FPS, цель до горна, матч на 25-й минуте, плашка «нет выкупа», конец
игры; Monkey King из каталога со сборкой через Radiance и целью из client/me (до горна и на 10-й минуте).
Окно клиента: первый запуск, всё настроено, настройки изменены во время матча, совет про счётчик FPS, чек-лист Dota
с красными строками и журналом для «Сообщить о проблеме», чек-лист без файлов Steam.
Нет иконки или шрифта — скрипт падает: заглушки вместо настоящих картинок не рисуются.
"""
import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tracker"))

import i18n as flat_i18n  # noqa: E402 — оверлей берёт модуль языка по короткому имени, окно — из пакета
from tracker import client_me, hero_catalog, i18n, installed, overlay, winprob  # noqa: E402

FONT_FILES = {("Segoe UI", False): "segoeui.ttf", ("Segoe UI", True): "segoeuib.ttf",
              ("Segoe UI Semibold", False): "seguisb.ttf", ("Segoe UI Semibold", True): "seguisb.ttf"}
BACKDROP = "#27352b"  # ровный тёмный фон вместо кадра игры: на снимке оценивается только сама панель
RADIANT = ["spectre", "bloodseeker", "crystal_maiden", "axe", "pudge"]
DIRE = ["oracle", "slark", "shredder", "skywrath_mage", "obsidian_destroyer"]


class Picks:
    """Готовые пики вместо съёмки экрана: составы матча 9127214273."""
    version = 1

    def __init__(self, dire=5, covered=()):
        self.slots = {"radiant": dict(enumerate(RADIANT)), "dire": dict(enumerate(DIRE[:dire]))}
        self.covered = list(covered)  # слоты врагов, закрытые счётчиком FPS внутри кадра игры

    def picks(self):
        return {"confirmed_slots": self.slots, "trouble": None,
                "occluded": {"radiant": [], "dire": self.covered}, "overlay": bool(self.covered)}

    def start(self, *_, **__):
        pass

    stop = finish = reset = start


CATALOG = ROOT / "tests" / "fixtures" / "catalog_v1"  # каталог v1 сервера, ужатый до шести героев
# Ответ client/me по контракту (design/builds-contract.md, раздел 4): Monkey King в пуле через Radiance.
ME = {"account_id": 1, "heroes": [{"hero_id": 114, "pos": 1, "build": {"core": "radiance", "timing": 16.6, "catalog": True},
                                   "goal": {"rule_id": "R-CORE", "text": "Radiance к 16:36"}}]}
ME_EN = {**ME, "heroes": [{**ME["heroes"][0], "goal": {"rule_id": "R-CORE", "text": "Radiance by 16:36"}}]}
MK_BUILDS = [{"core": "echo_sabre", "default": True, "n": 300, "share": 0.4, "timing": {"echo_sabre": 13.0},
              "key_items": ["power_treads", "echo_sabre", "desolator", "black_king_bar"]},
             {"core": "radiance", "n": 98, "share": 0.13, "timing": {"radiance": 16.6, "black_king_bar": 26.0},
              "key_items": ["power_treads", "radiance", "black_king_bar"]}]


def mk_catalog():
    """Каталог v1 и варианты сборки MK по форме контракта (в v1 их ещё нет: числа из сухого прогона 09.12)."""
    catalog = hero_catalog.load(str(CATALOG))
    pack = catalog.pack(114)
    pack["roles"]["1"]["builds"] = MK_BUILDS
    return catalog


def state(game_state, clock, hero_key="spectre", **player):
    items = player.pop("items", [])
    hero = {"name": "npc_dota_hero_" + hero_key, "alive": True, "buyback_cost": player.pop("buyback", 1242)}
    base = {"team_name": "radiant", "last_hits": 0, "deaths": 0, "kills": 0, "assists": 0, "gold": 600}
    return {"map": {"matchid": "9127214273", "name": "start", "game_state": game_state, "clock_time": clock,
                    "game_time": clock + 90, "radiant_score": player.pop("radiant", 0), "dire_score": player.pop("dire", 0),
                    "win_team": "none"},
            "hero": hero, "player": {**base, **player},
            "items": {"slot%d" % i: {"name": "item_" + key} for i, key in enumerate(items)}}


def scenes():
    live = dict(items=["power_treads", "radiance", "manta"], last_hits=191, deaths=2, kills=11, assists=9,
                gold_from_hero_kills=2975, gold_from_creep_kills=5475, radiant=26, dire=24)
    yield "1-выбор-героев", Picks(dire=3), [state(overlay.HERO_SELECTION, -80)]
    yield "2-стратегия", Picks(), [state(overlay.STRATEGY_TIME, -60)]
    yield "2б-стратегия-счётчик-fps", Picks(dire=3, covered=[3, 4]), [state(overlay.STRATEGY_TIME, -60)]
    yield "3-до-горна-цель", None, [state(overlay.PRE_GAME, -40)]
    yield "4-матч-25-минута", Picks(), [state(overlay.IN_GAME, 1440, gold=2100, **live),
                                       state(overlay.IN_GAME, 1500, gold=2100, **live)]
    yield "5-нет-выкупа", Picks(), [state(overlay.IN_GAME, 1440, gold=1200, **live),
                                   state(overlay.IN_GAME, 1500, gold=1200, **dict(live, deaths=5))]
    mk = dict(hero_key="monkey_king")
    yield "6а-mk-radiance-до-горна", None, [state(overlay.PRE_GAME, -40, **mk)]
    yield "6в-mk-условия-до-горна", None, [state(overlay.PRE_GAME, -40, **mk)]
    yield "6б-mk-radiance-10-минута", None, [state(overlay.IN_GAME, 600, items=["power_treads"], last_hits=62,
                                                   gold_from_hero_kills=400, gold_from_creep_kills=3600, **mk)]
    yield "6-конец-игры", Picks(), [state(overlay.IN_GAME, 600, last_hits=53), state(overlay.IN_GAME, 1200, last_hits=129),
                                   state(overlay.IN_GAME, 1800, last_hits=233),
                                   state(overlay.POST_GAME, 2717, last_hits=384)]


def font_for(tk_font, spec, cache={}):
    """Шрифт Pillow для шрифта холста: тот же файл Windows и тот же размер в пикселях, что выбрал Tk."""
    if spec not in cache:
        actual = tk_font(spec).actual()
        px = -actual["size"] if actual["size"] < 0 else actual["size"] * float(tk_font(spec)._tk.call("tk", "scaling"))
        name = FONT_FILES[(actual["family"], actual["weight"] == "bold")]
        cache[spec] = ImageFont.truetype(os.path.join(os.environ["WINDIR"], "Fonts", name), round(px))
    return cache[spec]


def wrap(tk_font, spec, text, width):
    """Перенос по словам с теми же ширинами, что меряет Tk."""
    if not width:
        return text.split("\n")
    measure = tk_font(spec).measure
    lines = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split(" "):
            trial = (cur + " " + word) if cur else word
            if cur and measure(trial) > width:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        lines.append(cur)
    return lines


def render(c, root, tkfont, folder, photos=(), backdrop=BACKDROP):
    """Объекты холста по порядку наложения -> картинка."""
    def tk_font(spec):
        return tkfont.Font(root=root, font=spec)

    width, height = int(c.cget("width")), int(c.cget("height"))
    img = Image.new("RGB", (width, height), backdrop)
    draw = ImageDraw.Draw(img)
    photos = {str(photo): photo for photo in photos}
    for item in c.find_all():
        kind, xy = c.type(item), [float(v) for v in c.coords(item)]
        fill = c.itemcget(item, "fill") or None if kind != "image" else None
        outline = c.itemcget(item, "outline") or None if kind in ("polygon", "rectangle", "oval") else None
        if kind == "polygon":
            xs, ys = xy[0::2], xy[1::2]
            box = (min(xs), min(ys), max(xs), max(ys))
            radius = xy[0] - box[0] if c.itemcget(item, "smooth") not in ("0", "", "false") else 0
            draw.rounded_rectangle(box, radius, fill=fill, outline=outline)
        elif kind == "rectangle":
            draw.rectangle(xy, fill=fill, outline=outline, width=round(float(c.itemcget(item, "width"))))
        elif kind == "oval":
            draw.ellipse(xy, fill=fill, outline=outline, width=round(float(c.itemcget(item, "width"))))
        elif kind == "line":
            draw.line(xy, fill=fill, width=round(float(c.itemcget(item, "width"))))
        elif kind == "image":
            photo = photos[c.itemcget(item, "image")]
            path = os.path.join(folder, "icon.png")
            photo.write(path, format="png")
            icon = Image.open(path).convert("RGBA")
            x0, y0 = c.bbox(item)[:2]
            img.paste(icon, (x0, y0), icon)
        elif kind == "text":
            spec = c.itemcget(item, "font")
            font = font_for(tk_font, spec)
            x0, y0, x1, _ = c.bbox(item)
            step = tk_font(spec).metrics("linespace")
            anchor = c.itemcget(item, "anchor")
            for n, line in enumerate(wrap(tk_font, spec, c.itemcget(item, "text"), float(c.itemcget(item, "width")))):
                top = y0 + n * step + (step - sum(font.getmetrics())) / 2
                if anchor.endswith("e"):
                    draw.text((x1, top), line, font=font, fill=fill, anchor="ra")
                elif anchor in ("center", "n", "s"):
                    draw.text(((x0 + x1) / 2, top), line, font=font, fill=fill, anchor="ma")
                else:
                    draw.text((x0, top), line, font=font, fill=fill)
        else:
            raise SystemExit("неизвестный объект холста: " + kind)
    return img


def shoot(name, picks, states, font_size, out, folder):
    clock = [1000.0]
    personal = "mk-" in name
    model = overlay.OverlayModel(screen_draft=picks, winprob_model=winprob.load(), clock=lambda: clock[0],
                                 catalog=mk_catalog() if personal else None)
    if personal:
        me = ME_EN if i18n.lang() == "en" else ME
        model.set_me(client_me.clean({**me, "consent_needed": True} if "условия" in name else me))
    win = overlay.OverlayWindow(model, x=0, y=0, font_size=font_size)
    try:
        for st in states:
            clock[0] += 60
            model._handle(st)  # не handle: ошибка в пакете должна уронить снимок, а не уйти в журнал
        frame = model.frame()
        if not frame["visible"]:
            raise SystemExit(name + ": кадр скрыт")
        win.draw(frame)
        deadline = time.monotonic() + 30
        while win.icons.pending and time.monotonic() < deadline:  # иконки качаются в фоне: ждём и рисуем заново
            time.sleep(0.2)
        win.draw(frame)
        missing = [key for key in icon_keys(frame) if win.icons.path(key) is None]
        if missing:
            raise SystemExit(name + ": нет иконок " + ", ".join(missing))
        render(win.canvas, win.root, win.tkfont, folder, win.photos.values()).save(os.path.join(out, name + ".png"))
        print(name, "·", " | ".join(text for text, _ in frame["lines"]))
    finally:
        win.root.destroy()


class Client:
    """Клиент без сети и диска: окну нужны только настройки и флаги обновления."""
    checking = False
    pending = None
    exit_code = 0
    gsi_token = "token"

    def __init__(self, **changed):
        self.settings = {"capture": False, "winprob": True, "usage": True, "font": 13, "alpha": 0.87, "gsi_port": 3011, **changed}


def panel_scenes(name):
    linked = {"account_id": "0", "name": name}
    yield "7-окно-первый-запуск", dict(dota_ok=False, profile=None, gsi=i18n.t("win.waiting"), idle=True, form={})
    yield "7б-окно-нет-steam", dict(dota_ok=None, steam=False, profile=None, gsi=i18n.t("win.waiting"), idle=True,
                                   form={})
    yield "8-окно-всё-готово", dict(dota_ok=True, profile=linked, idle=True, form={},
                                   gsi=i18n.t("gsi.first"))
    yield "9-окно-в-матче", dict(dota_ok=True, profile=linked, gsi=i18n.t("gsi.match"), idle=False,
                                form={"capture": True, "font": 15})
    yield "10-окно-счётчик-fps", dict(dota_ok=True, profile=linked, gsi=i18n.t("gsi.draft"), idle=False,
                                     form={}, overlay_tip=True, client={"capture": True})
    yield "11-окно-монитор-steam", dict(dota_ok=True, profile=linked, gsi=i18n.t("gsi.connected"), idle=True,
                                       form={}, overlay_tip={"steam": "F1"}, client={"capture": True})
    legacy = r"D:\GAMES\Steam\steamapps\common\dota 2 beta\game\dota\cfg\gamestate_integration\gamestate_integration_tracker.cfg"
    report = os.path.join(os.environ.get("LOCALAPPDATA", r"C:\Users\<user>\AppData\Local"), "DotaImprove", "profile",
                          "reports", "dotaimprove-0.1.13-20261209-213000.txt")
    yield "12-окно-чек-лист-красный", dict(dota_ok=True, profile=linked, gsi=i18n.t("gsi.first"), idle=True, form={},
                                          files={"flag": False, "mode": "fullscreen", "legacy": [legacy]},
                                          report_log=True,
                                          notes={"report": i18n.t("win.report.saved", name=os.path.basename(report))
                                                 + i18n.t("win.report.copied")})
    yield "14-окно-условия", dict(dota_ok=True, profile=linked, gsi=i18n.t("gsi.connected"), idle=True, form={},
                                 files={"flag": True, "mode": "borderless", "legacy": []},
                                 me={"account_id": 0, "heroes": [], "consent_needed": True, "seat": True})
    yield "15-окно-очередь", dict(dota_ok=True, profile=linked, gsi=i18n.t("gsi.first"), idle=True, form={},
                                 files={"flag": True, "mode": "borderless", "legacy": []},
                                 me={"account_id": 0, "heroes": [], "consent_needed": False, "seat": False, "queue": 7})
    yield "13-окно-чек-лист-зелёный", dict(dota_ok=True, profile=linked, gsi=i18n.t("gsi.match"), idle=False, form={},
                                          files={"flag": True, "mode": "borderless", "legacy": []})


def shoot_panel(name, scene, out, folder):
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    try:
        installed.dota_configured = lambda *_a, **_k: scene["dota_ok"]
        installed.Panel.run_account = lambda self, action: None  # без сети: привязку задаёт сцена
        installed.Panel.read_files = lambda self: None          # без файлов Steam: чек-лист задаёт сцена
        client = Client(**scene.get("client", {}))
        client.me = type("Me", (), {"data": scene.get("me")})()
        panel = installed.Panel(root, client, lambda: scene["idle"])
        panel.profile, panel.gsi_text, panel.notes = scene["profile"], scene["gsi"], dict(scene.get("notes", {}))
        panel.files, panel.report_log = scene.get("files"), scene.get("report_log", False)
        panel.form.update(scene["form"])
        panel.overlay_tip = scene.get("overlay_tip", False)
        panel.steam = scene.get("steam", True)
        panel.refresh()
        render(panel.canvas, root, panel.tkfont, folder, backdrop=installed.BG).save(os.path.join(out, name + ".png"))
        print(name, "·", panel.drawn["summary"])
    finally:
        root.destroy()


def icon_keys(frame):
    keys = [(frame["header"] or {}).get("hero_icon"), (frame["item"] or {}).get("icon")]
    keys += [chip["icon"] for chip in (frame["stage"] or {}).get("items", [])]
    keys += [enemy["icon"].replace("heroes/", "portraits/", 1) for enemy in (frame["draft"] or {}).get("enemies", [])]
    return [key for key in keys if key]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out")
    ap.add_argument("--font", type=int, default=12)
    ap.add_argument("--only", default="")
    ap.add_argument("--name", default="Игрок", help="имя профиля Steam на снимках окна клиента")
    ap.add_argument("--lang", default="both", choices=("ru", "en", "both"), help="язык снимков; both — оба, с суффиксом")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    langs = i18n.LANGS if args.lang == "both" else (args.lang,)
    with tempfile.TemporaryDirectory() as folder:
        for lang in langs:
            i18n.set_lang(lang)
            flat_i18n.set_lang(lang)
            suffix = "-" + lang if len(langs) > 1 else ""
            for name, picks, states in scenes():
                if args.only in name:
                    shoot(name + suffix, picks, states, args.font, args.out, folder)
            for name, scene in panel_scenes(args.name):
                if args.only in name:
                    shoot_panel(name + suffix, scene, args.out, folder)


if __name__ == "__main__":
    main()
