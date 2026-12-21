"""Fail-closed guards for disposable local UI development; not a security sandbox."""
import os
import socket
import tempfile
import threading
from pathlib import Path

DEV_DATABASE_URL = 'postgresql://witsmltest@127.0.0.1:25432/postgres'


def configure():
    if os.getenv('DRILLBIT_ISOLATED_TEST') != '1':
        return False
    if os.getenv('DATABASE_URL') != DEV_DATABASE_URL:
        raise RuntimeError('Isolated test mode requires the dedicated WITSML development database')
    raw = os.getenv('DRILLBIT_TEST_DATA_DIR', '')
    if not raw:
        raise RuntimeError('Isolated test mode requires DRILLBIT_TEST_DATA_DIR')
    path = Path(raw).resolve()
    if path == Path(tempfile.gettempdir()).resolve() or not path.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        raise RuntimeError('Isolated test data must be in a dedicated temporary directory')
    os.environ['DRILLBIT_TEST_DATA_DIR'] = str(path)
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_socketpair = socket.socketpair
    local = threading.local()

    def permitted(address):
        return (getattr(local, 'socketpair', False) or
                (isinstance(address, tuple) and len(address) >= 2 and address[0] in ('127.0.0.1', '::1') and address[1] in (25432, 18081, 18444)))

    def connect(sock, address):
        if not permitted(address):
            raise PermissionError('Outbound connections blocked in isolated test mode')
        return original_connect(sock, address)

    def connect_ex(sock, address):
        if not permitted(address):
            raise PermissionError('Outbound connections blocked in isolated test mode')
        return original_connect_ex(sock, address)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex

    def socketpair(*args, **kwargs):
        local.socketpair = True
        try:
            return original_socketpair(*args, **kwargs)
        finally:
            local.socketpair = False

    socket.socketpair = socketpair
    return True
