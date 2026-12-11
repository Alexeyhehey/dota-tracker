"""python -m server: HTTP-сервер, один рабочий поток очереди и планировщик опроса игроков."""
import os
import sys
import threading

from . import app, db as dbm, jobs, pipeline, usage


def scheduler(cfg, stop):
    """Раз в 10 минут ставит сбор игрокам, которых давно не опрашивали; ночью — свёртку статистики и копию."""
    db = dbm.connect(cfg.db)
    try:
        while not stop.is_set():
            try:
                pipeline.schedule(db, cfg=cfg)
                usage.nightly(db)
            except Exception as e:  # noqa: BLE001 — сбой планировщика не роняет сервер, следующий круг через 10 минут
                print("планировщик:", type(e).__name__, e, flush=True)
            stop.wait(600)
    finally:
        db.close()


def main():
    cfg = app.config()
    try:  # тестовый вход без Steam — только на этой машине; make_server проверяет то же самое ещё раз
        app.dev_login_guard(cfg)
        os.makedirs(cfg.data, exist_ok=True)
        srv = app.make_server(cfg)
    except app.DevLoginRefused as e:
        print("отказ старта:", e, file=sys.stderr, flush=True)
        sys.exit(2)
    db = dbm.connect(cfg.db)
    try:
        pipeline.orphan_counts(cfg, db)  # счётчики OpenDota от задачи, прерванной прошлым остановом
    finally:
        db.close()
    stop = threading.Event()
    threads = [threading.Thread(target=jobs.worker, args=(cfg.db, pipeline.handlers(cfg), stop), name="worker"),
               threading.Thread(target=scheduler, args=(cfg, stop), name="scheduler")]
    for t in threads:
        t.start()
    print(f"dota-tracker server: {cfg.base_url} ({cfg.host} порт {cfg.port}), база {cfg.db}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        srv.server_close()
        for t in threads:
            t.join()


if __name__ == "__main__":
    main()
