"""python -m server: HTTP-сервер и один рабочий поток очереди."""
import os
import threading

from . import app, jobs


def main():
    cfg = app.config()
    os.makedirs(cfg.data, exist_ok=True)
    srv = app.make_server(cfg)
    stop = threading.Event()
    worker = threading.Thread(target=jobs.worker, args=(cfg.db, {}, stop), name="worker")
    worker.start()
    print(f"dota-tracker server: {cfg.base_url} (127.0.0.1:{cfg.port}), база {cfg.db}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        srv.server_close()
        worker.join()


if __name__ == "__main__":
    main()
