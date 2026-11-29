"""Exercise config reload and the private MQTT broker without accessing a PLC."""
from pathlib import Path
import subprocess
import sys
import time
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
import launcher

root = launcher.ROOT
def collector():
    expected = str(root / 'runtime/telegraf/telegraf.exe').lower()
    return [process.pid for process in psutil.process_iter(['exe'])
            if (process.info['exe'] or '').lower() == expected]

before = collector()
assert len(before) == 1
conf = root / 'data/telegraf.conf'
original = conf.read_bytes()
temporary = conf.with_suffix('.check')
temporary.write_bytes(original + b'\n# Windows reload verification\n')
temporary.replace(conf)
until = time.monotonic() + 45
while time.monotonic() < until:
    after = collector()
    if len(after) == 1 and after != before:
        break
    time.sleep(1)
else:
    raise AssertionError('Collector was not reloaded')
temporary.write_bytes(original)
temporary.replace(conf)
print('Collector restarted after atomic configuration update.')
binpath = root / 'runtime/mosquitto'
receiver = subprocess.Popen([str(binpath / 'mosquitto_sub.exe'), '-h', '127.0.0.1', '-p', '11883',
    '-t', 'drillbit/package-check', '-C', '1', '-W', '10'], stdout=subprocess.PIPE,
    creationflags=subprocess.CREATE_NO_WINDOW)
try:
    time.sleep(1)
    subprocess.run([str(binpath / 'mosquitto_pub.exe'), '-h', '127.0.0.1', '-p', '11883',
        '-t', 'drillbit/package-check', '-m', 'ok'], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    output, _ = receiver.communicate(timeout=12)
    assert output.strip() == b'ok'
finally:
    if receiver.poll() is None:
        receiver.terminate()
        receiver.wait()
print('Native MQTT publish/subscribe passed.')
