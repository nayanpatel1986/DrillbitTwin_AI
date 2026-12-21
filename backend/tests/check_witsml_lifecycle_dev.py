"""Exercise actual managed process states only in the disposable environment."""
import os
import time
from services.isolated_app_mode import configure

configure()
from services.witsml_dev_lifecycle import lifecycle

assert lifecycle.status()['state'] == 'stopped'
wsdl = os.environ['WITSML_DEV_WSDL']
try:
    os.environ['WITSML_DEV_WSDL'] = wsdl + '.missing'
    assert lifecycle.start()['state'] == 'failed'
    os.environ['WITSML_DEV_WSDL'] = wsdl
    state = lifecycle.start()['state']
    assert state in ('starting', 'healthy'), state
    for _ in range(100):
        status = lifecycle.status()
        if status['state'] == 'healthy':
            break
        assert status['state'] == 'starting', status
        time.sleep(.1)
    else:
        raise AssertionError('Managed process did not become healthy')
    print('Started:', status['state'], status['endpoint'])
    lifecycle.child.kill()
    lifecycle.child.wait(timeout=5)
    assert lifecycle.status()['state'] == 'failed'
    assert lifecycle.start()['state'] in ('starting', 'healthy')
    for _ in range(100):
        status = lifecycle.status()
        if status['state'] == 'healthy':
            break
        assert status['state'] == 'starting', status
        time.sleep(.1)
    else:
        raise AssertionError('Managed process did not recover')
    assert lifecycle.stop()['state'] == 'stopped'
    print('Missing WSDL, starting, healthy, forced failure, restart recovery and stopped checks passed')
finally:
    os.environ['WITSML_DEV_WSDL'] = wsdl
    lifecycle.stop()
