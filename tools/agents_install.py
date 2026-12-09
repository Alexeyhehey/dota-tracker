"""Ставит роли команды разработки (.claude/agents/di-*.md) в ~/.claude/agents/, чтобы Claude Code видел их из любой
папки, а не только в сессии внутри репозитория. Повторный запуск обновляет; чужие файлы в папке не трогает.

    python tools/agents_install.py            # поставить или обновить
    python tools/agents_install.py --check    # только показать, что устарело (код 1, если есть отличия)
"""
import argparse
import glob
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, ".claude", "agents")


def roles(source=SOURCE):
    return sorted(glob.glob(os.path.join(source, "di-*.md")))


def read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def plan(source=SOURCE, target=None):
    """[(имя, состояние)]: new — нет в целевой папке, changed — отличается, same — совпадает."""
    target = target or os.path.join(os.path.expanduser("~"), ".claude", "agents")
    out = []
    for path in roles(source):
        name = os.path.basename(path)
        have = read(os.path.join(target, name))
        out.append((name, "new" if have is None else "same" if have == read(path) else "changed"))
    return out


def install(source=SOURCE, target=None):
    target = target or os.path.join(os.path.expanduser("~"), ".claude", "agents")
    os.makedirs(target, exist_ok=True)
    done = []
    for name, state in plan(source, target):
        if state != "same":
            shutil.copyfile(os.path.join(source, name), os.path.join(target, name))
            done.append((name, state))
    return done


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="только показать отличия")
    parser.add_argument("--target", help="папка вместо ~/.claude/agents")
    args = parser.parse_args(argv)
    if args.check:
        stale = [(n, s) for n, s in plan(target=args.target) if s != "same"]
        for name, state in stale:
            print(state, name)
        print("всё совпадает" if not stale else "устарело: %d" % len(stale))
        return 1 if stale else 0
    done = install(target=args.target)
    for name, state in done:
        print("обновлено" if state == "changed" else "поставлено", name)
    print("ролей: %d, изменено: %d" % (len(roles()), len(done)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
