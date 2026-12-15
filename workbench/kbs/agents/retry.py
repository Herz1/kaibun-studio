"""Bounded, cancellable retries for transient provider errors."""
import time

from kbs.pipeline import control

BACKOFF = (20, 60, 180)


def wait(seconds):
    for _ in range(seconds):
        control.checkpoint()
        time.sleep(1)
    control.checkpoint()


def call(invoke, transient, failed, notify):
    for attempt in range(len(BACKOFF)+1):
        control.checkpoint()
        try:
            return invoke()
        except control.Cancelled:
            raise
        except Exception as exc:
            message = failed(exc)
            if attempt == len(BACKOFF) or not transient(exc):
                raise
            delay = BACKOFF[attempt]
            notify(f'{message} · 第 {attempt+2} 次尝试将在 {delay} 秒后开始')
            wait(delay)
