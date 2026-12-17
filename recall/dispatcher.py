from .jobs import db, dispatch, log, time

if __name__ == "__main__":
    db.init()
    while True:
        try:
            dispatch()
        except Exception as exc:
            log.warning("Dispatch failed: %s", type(exc).__name__)
        time.sleep(2)
