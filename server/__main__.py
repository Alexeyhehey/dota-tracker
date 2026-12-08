"""python -m server: HTTP-сервер, один рабочий поток очереди и планировщик опроса игроков."""
import os
import threading

from . import app, db as dbm, jobs, pipeline


def scheduler(cfg, stop):
    """Раз в 10 минут ставит сбор игрокам, которых давно не опрашивали."""
    db = dbm.connect(cfg.db)
    try:
        while not stop.is_set():
            pipeline.schedule(db, cfg=cfg)
            stop.wait(600)
    finally:
        db.close()


def main():
    cfg = app.config()
    os.makedirs(cfg.data, exist_ok=True)
    srv = app.make_server(cfg)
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
