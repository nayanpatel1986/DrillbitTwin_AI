"""Measure Ask DrillBit Twin alongside the RUNNING application (read-only).

Run after "DrillbitTwin start.exe" has finished:  runtime\\python\\python.exe ai_benchmark.py
It signs in with an application account (asked here, not stored), asks a fixed set of questions including follow-ups,
and records answer mode, tools used, latency, the local model's peak memory and the PC's free memory to
logs\\ai_benchmark_<time>.json. Nothing is sent outside this PC.
"""
import getpass
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = 'http://127.0.0.1:8081/api'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
QUESTIONS = [
    ('Show standpipe pressure for the last hour', False),
    ('and the hook load?', True),
    ('What was the average WOB and RPM over the last 6 hours?', False),
    ('Which connections exceeded the target today?', False),
    ('how about yesterday?', True),
    ("Compare today's on-bottom ROP with yesterday", False),
    ('Show trip-in versus trip-out performance', False),
    ('How much time did we spend circulating in the last 24 hours?', False),
    ('Any NPT or events recorded in the last 2 days?', False),
    ('How are we doing against the approved benchmarks today?', False),
    ('What changed when ROP decreased?', False),
    ('Which parameters are missing for ECD, and where do I enter them?', False),
    ('Why is MSE not shown?', False),
    ('What does the Drilling Intelligence Index mean?', False),
    ('Where do I confirm the sensor units?', False),
    ('Show me the pressure', False),
    ('Set the WOB setpoint to 25 t', False),
]


def call(path, data=None, token=None, form=False, timeout=240):
    headers = {'Authorization': 'Bearer ' + token} if token else {}
    if form:
        body = urllib.parse.urlencode(data).encode()
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    else:
        body = json.dumps(data).encode() if data is not None else None
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(BASE + path, data=body, headers=headers)
    with OPENER.open(req, timeout=timeout) as r:
        return json.loads(r.read())


def main():
    sys.path.insert(0, str(ROOT))
    import local_ai
    user = input('DrillBit Twin user name: ').strip()
    token = call('/auth/login', {'username': user, 'password': getpass.getpass('Password: ')}, form=True)['access_token']
    st = call('/analytics/assistant/status', token=token)
    rt = {}
    try:
        rt = json.loads((ROOT / 'data' / 'ai' / 'runtime.json').read_text())
    except (OSError, ValueError):
        pass
    print('Assistant:', 'local model ' + str(st['llm'].get('model')) if st['llm']['available'] else 'LIMITED MODE - ' + str(st['llm'].get('reason')))
    tot, avail0 = local_ai.system_memory_mb()
    hist, results = [], []
    for q, follow in QUESTIONS:
        t0 = time.time()
        try:
            a = call('/analytics/assistant/ask', {'question': q, 'history': hist if follow else hist[-1:] if hist else []}, token)
            err = None
        except Exception as exc:  # noqa: BLE001
            a, err = {}, str(exc)[:200]
        dt = round(time.time() - t0, 2)
        if a.get('turn', {}).get('tool'):
            hist = (hist + [a['turn']])[-4:]
        r = {'q': q, 'followup': follow, 's': dt, 'mode': a.get('mode'), 'planner': a.get('planner'), 'tools': [c['tool'] for c in a.get('calls') or []],
             'worded_by_model': a.get('worded_by_model'), 'clarify': bool(a.get('clarify')), 'unsupported': bool(a.get('unsupported')), 'answer': (a.get('text') or '')[:300], 'error': err}
        results.append(r)
        print(f"{dt:6.1f} s  {r['mode'] or '-':12} {','.join(r['tools']) or ('clarify' if r['clarify'] else 'unsupported' if r['unsupported'] else '-'):22} {q}")
    lat = sorted(r['s'] for r in results if not r['error'])
    summary = {'at': time.strftime('%Y-%m-%d %H:%M:%S'), 'assistant_status': st['llm'], 'questions': len(results),
               'errors': sum(1 for r in results if r['error']), 'latency_median_s': lat[len(lat) // 2] if lat else None, 'latency_max_s': lat[-1] if lat else None,
               'model_peak_memory_mb': local_ai.peak_memory_mb(rt['pid']) if rt.get('pid') else None, 'ram_total_mb': tot, 'ram_available_before_mb': avail0,
               'ram_available_after_mb': local_ai.system_memory_mb()[1], 'results': results}
    out = ROOT / 'logs' / f"ai_benchmark_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out.write_text(json.dumps(summary, indent=2))
    print(f"\nMedian {summary['latency_median_s']} s, max {summary['latency_max_s']} s, model peak memory {summary['model_peak_memory_mb']} MB, "
          f"RAM available {summary['ram_available_after_mb']} of {tot} MB. Saved {out}")


if __name__ == '__main__':
    main()
