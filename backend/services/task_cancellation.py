"""Cooperative cancellation scoped to a single run and its worker threads."""
from contextlib import contextmanager
import threading

_local = threading.local()


class TaskCancelled(BaseException):
    """Execution owners handle cancellation separately from network failures."""


def current_event():
    return getattr(_local, 'event', None)


def check_cancelled():
    event = current_event()
    if event is not None and event.is_set():
        raise TaskCancelled('用户已停止本次执行；已完成的数据保留')


@contextmanager
def cancellation_scope(event):
    previous = current_event()
    _local.event = event
    try:
        yield
    finally:
        _local.event = previous


def run_cancellable(event, func, *args, **kwargs):
    with cancellation_scope(event):
        check_cancelled()
        result = func(*args, **kwargs)
        check_cancelled()
        return result
