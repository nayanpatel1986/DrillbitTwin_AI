"""Exercise the isolated range producer's advertised DataItem boundary."""

import os
import threading
import time
from queue import Queue
from unittest.mock import patch

import psutil

from services import witsml_dev_etp12 as etp
from services import witsml21_dev_channels as channels

assert os.getenv('WITSML_DEV_DATABASE_URL') == etp.DEV_DB


class Connection:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def begin(self):
        return self

    def rollback(self):
        pass

    def execute(self, *_):
        pass


def fake_pages(_conn, _client, _ranges, cancelled):
    left = etp.RANGE_ITEM_LIMIT + 1
    while left and not cancelled.is_set():
        size = min(256, left)
        yield [0] * size
        left -= size


output = Queue(maxsize=2)
cancelled = threading.Event()
process = psutil.Process()
rss_before = process.memory_info().rss
rss_peak = rss_before
started = time.monotonic()
with patch.object(etp.engine, 'connect', return_value=Connection()), \
        patch.object(channels, 'iter_channel_range_pages', side_effect=fake_pages):
    worker = threading.Thread(target=etp.produce_range_pages,
        args=('synthetic-client', [], cancelled, output), daemon=True)
    worker.start()
    count = 0
    while True:
        kind, value = output.get(timeout=10)
        rss_peak = max(rss_peak, process.memory_info().rss)
        if kind == 'page':
            count += len(value)
        else:
            assert kind == 'limit', (kind, value)
            break
    worker.join(timeout=5)
    assert not worker.is_alive()
assert count == etp.RANGE_ITEM_LIMIT
print(f'PASS: {count} synthetic DataItems reached the advertised limit; '
      f'elapsed={time.monotonic()-started:.2f}s RSS_delta_peak={rss_peak-rss_before} bytes')
