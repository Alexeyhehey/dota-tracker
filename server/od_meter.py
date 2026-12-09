"""python server/od_meter.py <скрипт> [аргументы]: запускает скрипт tracker/ или tools/ как __main__ и считает
каждую попытку запроса к api.opendota.com (байт в файл DT_OD_COUNT). При DT_OD_ALLOW запросы сверх числа не
уходят: вместо них od.OpenDotaLimit — сбор сохраняет скачанное и выходит, как при лимите самой OpenDota; рядом
появляется файл <DT_OD_COUNT>.limit — по нему сервер отличает отказ бюджета от любого другого сбоя.

Отдельный файл, а не правка tracker/od.py: счётчик видит и запросы мимо od (если появятся), а скрипты сбора
не знают о сервере. Только стандартная библиотека; без DT_OD_COUNT — обычный запуск скрипта."""
import os
import runpy
import sys
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = "api.opendota.com"


def _limit_error():
    sys.path.insert(0, os.path.join(ROOT, "tracker"))
    import od  # тот же модуль, что у скрипта: его except od.OpenDotaLimit поймает
    return od.OpenDotaLimit("OpenDota: дневной бюджет сервера на эту задачу исчерпан, запросов не делаю")


def install(count, allow=None):
    """Подменяет urllib.request.urlopen счётчиком; allow — сколько запросов можно (None — без предела)."""
    real = urllib.request.urlopen

    def urlopen(req, *args, **kwargs):
        url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
        if urllib.parse.urlsplit(url).hostname == HOST:
            try:
                done = os.path.getsize(count)
            except OSError:
                done = 0
            if allow is not None and done >= allow:
                with open(count + ".limit", "w"):  # признак для сервера: процесс упал именно на бюджете
                    pass
                raise _limit_error()
            with open(count, "ab") as f:
                f.write(b".")
        return real(req, *args, **kwargs)

    urllib.request.urlopen = urlopen


def main():
    script = os.path.abspath(sys.argv[1])
    sys.argv = sys.argv[1:]
    sys.path[0] = os.path.dirname(script)
    count = os.environ.get("DT_OD_COUNT")
    if count:
        allow = os.environ.get("DT_OD_ALLOW")
        install(count, int(allow) if allow and allow.isdigit() else None)
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
