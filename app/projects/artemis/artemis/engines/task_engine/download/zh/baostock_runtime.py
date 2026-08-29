"""Bounded lifecycle helpers for BaoStock's process-global socket session."""

from __future__ import annotations

import socket
import threading
from typing import Any

import baostock as bs
import baostock.common.context as bs_context


_LOGIN_LOCK = threading.Lock()


def _timeout_value(value: Any) -> float:
    timeout = float(value or 30.0)
    if timeout <= 0:
        raise ValueError("baostock_socket_timeout_seconds must be positive")
    return timeout


def configure_baostock_socket_timeout(timeout_seconds: Any) -> float:
    """Apply a read/write timeout to the active BaoStock global socket."""
    timeout = _timeout_value(timeout_seconds)
    active_socket = getattr(bs_context, "default_socket", None)
    if active_socket is None:
        raise RuntimeError("BaoStock socket is not connected")
    active_socket.settimeout(timeout)
    return timeout


def close_baostock_socket() -> None:
    """Close a possibly corrupt socket without waiting for a logout response."""
    active_socket = getattr(bs_context, "default_socket", None)
    if active_socket is not None:
        try:
            active_socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        finally:
            active_socket.close()
    setattr(bs_context, "default_socket", None)


def login_baostock(timeout_seconds: Any):
    """Login with a bounded connect/read timeout, then retain that timeout."""
    timeout = _timeout_value(timeout_seconds)
    with _LOGIN_LOCK:
        previous_default = socket.getdefaulttimeout()
        socket.setdefaulttimeout(timeout)
        try:
            result = bs.login()
        finally:
            socket.setdefaulttimeout(previous_default)
    if getattr(result, "error_code", None) == "0":
        configure_baostock_socket_timeout(timeout)
    return result


def reconnect_baostock(timeout_seconds: Any):
    """Discard the current connection and create a fresh bounded session."""
    close_baostock_socket()
    return login_baostock(timeout_seconds)


def logout_baostock() -> None:
    """Best-effort protocol logout followed by an unconditional local close."""
    try:
        if getattr(bs_context, "default_socket", None) is not None:
            bs.logout()
    finally:
        close_baostock_socket()
