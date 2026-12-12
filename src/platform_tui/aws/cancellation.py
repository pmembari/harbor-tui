"""Cooperative cancellation shared by UI worker threads."""
from contextvars import ContextVar
from threading import Event

current = ContextVar("operation_cancel", default=None)

class OperationStopped(RuntimeError):
    pass

def checkpoint():
    token = current.get()
    if token is not None and token.is_set():
        raise OperationStopped("Operation stopped")

def invoke(token, function, args, kwargs):
    reset = current.set(token)
    try:
        checkpoint()
        value = function(*args, **kwargs)
        checkpoint()
        return value
    finally:
        current.reset(reset)
