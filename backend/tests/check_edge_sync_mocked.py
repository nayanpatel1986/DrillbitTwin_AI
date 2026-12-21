"""Exercise sync buffering using a mock transport and temporary storage only."""
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

if os.getenv('DRILLBIT_ISOLATED_TEST') != '1':
    raise SystemExit('Isolated test environment required')
from services.isolated_app_mode import configure
configure()
import requests
from services import sync_agent as sync_module

with tempfile.TemporaryDirectory(prefix='edge-sync-mock-') as temp:
    root = Path(temp)
    with patch.object(sync_module, 'DATA_DIR', root), patch.object(sync_module, 'BUFFER_DIR', root / 'buffer'), \
         patch.object(sync_module, 'STATE_FILE', root / 'state.json'), patch.object(sync_module, '_active_well_payload', return_value=None):
        agent = sync_module.SyncAgent()
        agent.config.update(enabled=True, centralUrl='https://example.invalid', deviceId='synthetic', deviceToken='test-token')
        agent.enqueue_telemetry({'test': 12.5}, now_ms=1767225600000)
        with patch.object(sync_module.requests, 'post', side_effect=requests.ConnectionError('mock offline')) as post:
            agent.flush()
            assert post.called and len(agent._buffer_files()) == 1
        response = type('Response', (), {'status_code': 200, 'text': 'ok'})()
        with patch.object(sync_module.requests, 'post', return_value=response) as post:
            agent.flush()
            assert post.called and len(agent._buffer_files()) == 0
            assert post.call_args.kwargs['verify'] is not False
        assert not agent.running
print('Mocked Edge Sync buffered offline data and replayed it after recovery without real network traffic')
