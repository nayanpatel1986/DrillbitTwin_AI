"""Launch the unchanged application, with an explicit isolated verification mode."""
import os
import signal
import uvicorn
import main

if hasattr(signal, 'SIGBREAK'):
    signal.signal(signal.SIGBREAK, lambda *_: signal.raise_signal(signal.SIGINT))

if os.environ.get('DRILLBIT_TEST_NO_PLC') == '1':
    # Package verification must not contact PLCs or send data to central servers.
    for agent in (main.sync_agent, main.etp_agent, main.central_message_agent):
        agent.start = lambda: None

uvicorn.run(main.app, host='127.0.0.1', port=18000)
