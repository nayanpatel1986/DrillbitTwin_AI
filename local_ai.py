"""Local AI runtime helper for the DrillBit Twin launcher (offline; no network, no downloads).

The launcher calls prepare() after the web server is ready. If the offline AI bundle is installed and enabled it returns the
llama-server command line bound to 127.0.0.1 on a free port; the launcher starts it as an optional child process and then
calls write_runtime(), which tells the backend where the model is. If anything is missing the application starts normally
and the assistant runs in limited mode.
"""
import json
import os
import socket
import sys
import time
from pathlib import Path

PORTS = (18095, 18096, 18097, 18098, 18099)


def _cfg_path(root):
    return Path(root) / 'data' / 'ai' / 'config.json'


def _runtime_path(root):
    return Path(root) / 'data' / 'ai' / 'runtime.json'


def exe_path(root):
    return Path(root) / 'runtime' / 'llm' / ('llama-server.exe' if os.name == 'nt' else 'llama-server')


def load_config(root):
    try:
        return json.loads(_cfg_path(root).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(('127.0.0.1', port))
            return True
        except OSError:
            return False


def threads_default():
    n = os.cpu_count() or 4
    return max(2, min(8, n // 2))


def prepare(root, log=print):
    clear_runtime(root)
    cfg = load_config(root)
    if not cfg:
        return None
    if not cfg.get('enabled'):
        log('Local AI is installed but disabled (data/ai/config.json). Assistant runs in limited mode.')
        return None
    exe, model = exe_path(root), Path(root) / cfg['model_path']
    if not exe.exists():
        log(f'Local AI not started: {exe} is missing. Re-run the AI installer.')
        return None
    if not model.exists():
        log(f'Local AI not started: model file {model} is missing. Re-run the AI installer.')
        return None
    ports = [int(cfg.get('port') or PORTS[0])] + [p for p in PORTS if p != int(cfg.get('port') or 0)]
    port = next((p for p in ports if port_free(p)), None)
    if port is None:
        log(f'Local AI not started: ports {ports} are all in use. Assistant runs in limited mode.')
        return None
    args = [exe, '-m', model, '--host', '127.0.0.1', '--port', port, '-c', int(cfg.get('context', 8192)), '-t', int(cfg.get('threads') or threads_default()),
            '-np', 1, '--alias', cfg.get('alias', 'local-model')] + list(cfg.get('extra_args') or [])
    return {'args': [str(a) for a in args], 'cwd': str(exe.parent), 'port': port, 'alias': cfg.get('alias', 'local-model'), 'model_file': model.name}


def write_runtime(root, plan, pid):
    p = _runtime_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({'enabled': True, 'api': 'openai', 'endpoint': f"http://127.0.0.1:{plan['port']}", 'model': plan['alias'],
                             'model_file': plan['model_file'], 'pid': pid, 'started_at': time.time()}, indent=2), encoding='utf-8')


def clear_runtime(root):
    try:
        _runtime_path(root).unlink()
    except OSError:
        pass


def peak_memory_mb(pid):
    """Peak working set (Windows) / VmHWM (Linux) of a process in MB, or None."""
    try:
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD), ('PeakWorkingSetSize', ctypes.c_size_t),
                            ('WorkingSetSize', ctypes.c_size_t), ('QuotaPeakPagedPoolUsage', ctypes.c_size_t), ('QuotaPagedPoolUsage', ctypes.c_size_t),
                            ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t), ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                            ('PagefileUsage', ctypes.c_size_t), ('PeakPagefileUsage', ctypes.c_size_t)]
            h = ctypes.windll.kernel32.OpenProcess(0x1000 | 0x0010, False, int(pid))
            if not h:
                return None
            c = PMC()
            c.cb = ctypes.sizeof(PMC)
            ok = ctypes.windll.psapi.GetProcessMemoryInfo(h, ctypes.byref(c), c.cb)
            ctypes.windll.kernel32.CloseHandle(h)
            return round(c.PeakWorkingSetSize / 1048576) if ok else None
        with open(f'/proc/{int(pid)}/status') as f:
            for line in f:
                if line.startswith('VmHWM:'):
                    return round(int(line.split()[1]) / 1024)
    except Exception:  # noqa: BLE001
        return None
    return None


def system_memory_mb():
    """(total, available) physical memory in MB."""
    try:
        if os.name == 'nt':
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong), ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                            ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong), ('ullTotalVirtual', ctypes.c_ulonglong),
                            ('ullAvailVirtual', ctypes.c_ulonglong), ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return round(m.ullTotalPhys / 1048576), round(m.ullAvailPhys / 1048576)
        info = {}
        with open('/proc/meminfo') as f:
            for line in f:
                k, v = line.split(':')
                info[k] = int(v.split()[0])
        return round(info['MemTotal'] / 1024), round(info.get('MemAvailable', 0) / 1024)
    except Exception:  # noqa: BLE001
        return None, None


if __name__ == '__main__':
    root = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
    print(json.dumps({'config': load_config(root), 'plan': prepare(root)}, indent=2, default=str))
