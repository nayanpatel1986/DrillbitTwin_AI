"""Live readings: one stalled screen must not hold up the others, and background threads must not touch the sockets."""
import asyncio
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import websocket_server as ws  # noqa: E402


class Screen:
    def __init__(self, stalled=False):
        self.stalled, self.got, self.loop = stalled, [], None

    async def send_json(self, message):
        self.loop = asyncio.get_running_loop()
        if self.stalled:
            await asyncio.sleep(60)
        self.got.append(message)


def test_a_stalled_screen_is_dropped_and_the_others_get_the_reading_at_once(monkeypatch):
    monkeypatch.setattr(ws, "SEND_TIMEOUT_S", 0.2)
    manager, stalled, good = ws.WebSocketManager(), Screen(stalled=True), [Screen() for _ in range(5)]
    manager.active_connections = {stalled, *good}

    async def run():
        sending = asyncio.create_task(manager.broadcast({"WOB": 1}))
        await asyncio.sleep(0.05)
        assert all(len(s.got) == 1 for s in good)
        await sending
    asyncio.run(run())
    assert manager.active_connections == set(good)


def test_a_background_thread_sends_on_the_servers_own_loop():
    manager, screen = ws.WebSocketManager(), Screen()
    manager.active_connections = {screen}
    manager.broadcast_from_thread({"WOB": 1})            # server not started yet: nothing happens
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    while not loop.is_running():
        time.sleep(0.01)
    manager.loop = loop
    manager.broadcast_from_thread({"WOB": 2})
    loop.call_soon_threadsafe(loop.stop)
    assert screen.loop is loop and [m["WOB"] for m in screen.got] == [2]
