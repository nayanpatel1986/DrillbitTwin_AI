"""Run only with the disposable WITSML database and isolated test environment."""
import asyncio
import socket

import main

assert main.ISOLATED_TEST
assert not main.analytics_engine.running
assert not main.sync_agent.running
assert not main.etp_agent.running
asyncio.run(main.startup_event())
assert not main.analytics_engine.running
assert not main.sync_agent.running
assert not main.etp_agent.running
assert main.central_message_agent._task is None
assert not any(getattr(route, 'path', '').startswith('/analytics') for route in main.app.routes)
with socket.socket() as sock:
    try:
        sock.connect(('127.0.0.1', 502))
    except PermissionError:
        pass
    else:
        raise AssertionError('PLC connection was not blocked')
print('Isolated startup, disabled agents and outbound socket guard passed')
