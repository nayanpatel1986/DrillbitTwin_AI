"""DrillBit Twin - Local AI offline installer.

Runs with the application's own Python (runtime\\python\\python.exe). Uses no network, pip, npm, downloads, accounts or API keys.

    install            verify the bundle, back up, install runtime + model + application update, self-test (default)
    verify             only check the bundle files against manifest.json
    rollback [DIR]     restore the most recent (or the given) backup made by this installer
    disable / enable   turn the local model off/on without removing files (assistant uses limited mode when off)
    selftest           start the installed model alone, measure load time, latency and memory, stop it

Options: --app PATH  --model auto|qwen3-4b|qwen2.5-1.5b|none  --skip-selftest  --threads N  --context N
"""
import argparse
import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

BUNDLE = Path(__file__).resolve().parent
MANIFEST = BUNDLE / 'manifest.json'
STAMP = time.strftime('%Y%m%d_%H%M%S')
LOGF = None
MODELS = {
    'qwen3-4b': {'file': 'models/Qwen3-4B-Q4_K_M.gguf', 'alias': 'qwen3-4b-q4_k_m', 'min_ram_gb': 11.5, 'context': 3072, 'disk_gb': 3.2},
    'qwen2.5-1.5b': {'file': 'models/qwen2.5-1.5b-instruct-q4_k_m.gguf', 'alias': 'qwen2.5-1.5b-instruct-q4_k_m', 'min_ram_gb': 7.5, 'context': 3072, 'disk_gb': 1.6},
}
RUNTIME_ZIP_ROLE = 'llama-runtime'


class InstallError(Exception):
    pass


def log(msg):
    line = time.strftime('%Y-%m-%d %H:%M:%S ') + str(msg)
    print(line, flush=True)
    if LOGF:
        with open(LOGF, 'a', encoding='utf-8') as f:
            f.write(line + '\n')


def sha256(p, chunk=8 * 1024 * 1024):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def manifest():
    try:
        return json.loads(MANIFEST.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise InstallError(f'manifest.json missing or unreadable in {BUNDLE}: {exc}')


def ram_gb():
    sys.path.insert(0, str(BUNDLE / 'payload' / 'app'))
    import local_ai
    tot, avail = local_ai.system_memory_mb()
    return (tot or 0) / 1024, (avail or 0) / 1024


def find_app(arg):
    cands = [Path(arg)] if arg else [BUNDLE.parent, BUNDLE.parent.parent, Path.cwd()]
    for c in cands:
        if (c / 'launcher.py').exists() and (c / 'backend').is_dir():
            return c.resolve()
    raise InstallError('DrillBit Twin application folder not found. Run: "Install Local AI.bat" "C:\\path\\to\\DrillbitTwin_Windows_Offline"')


def app_running(app):
    try:
        st = json.loads((app / 'data' / 'launcher.json').read_text())
        req = urllib.request.Request('http://127.0.0.1:18091/status', headers={'Authorization': 'Token ' + st['token']})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=3) as r:
            return json.loads(r.read()).get('root') == str(app)
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ verification
def verify(m, needed_roles=None, quiet=False):
    """Returns (problems, missing_transfer). Checks every included file and the transferred files that are needed."""
    problems, missing = [], []
    for rel, info in m['files'].items():
        p = BUNDLE / rel
        if info.get('status') == 'to_transfer' and needed_roles is not None and info.get('role') not in needed_roles:
            continue
        if not p.exists():
            (missing if info.get('status') == 'to_transfer' else problems).append(rel)
            continue
        if not info.get('sha256'):
            if not quiet:
                log(f'  present (no published checksum)  {rel}')
            continue
        got = sha256(p)
        if got != info['sha256']:
            problems.append(f'{rel}: checksum mismatch (expected {info["sha256"][:16]}…, found {got[:16]}…) - file corrupted or wrong version')
        elif not quiet:
            log(f'  OK  {rel}')
    return problems, missing


def choose_model(m, want, ram):
    present = {k: (BUNDLE / v['file']).exists() for k, v in MODELS.items()}
    if want == 'none':
        return None
    if want != 'auto':
        if want not in MODELS:
            raise InstallError(f'unknown model {want}; choose auto, qwen3-4b, qwen2.5-1.5b or none')
        if ram < MODELS[want]['min_ram_gb']:
            log(f'WARNING: {want} needs at least {MODELS[want]["min_ram_gb"]} GB RAM; this PC has {ram:.1f} GB.')
        return want
    for k in ('qwen3-4b', 'qwen2.5-1.5b'):
        if ram >= MODELS[k]['min_ram_gb'] and present[k]:
            return k
    for k in ('qwen3-4b', 'qwen2.5-1.5b'):
        if ram >= MODELS[k]['min_ram_gb']:
            return k
    return None


# ------------------------------------------------------------------ backup / rollback
class Tx:
    def __init__(self, app):
        self.app = app
        self.dir = app / '_backups' / f'localai_{STAMP}'
        self.saved, self.created = [], []

    def save(self, rel):
        src = self.app / rel
        if rel in self.saved or rel in self.created:
            return
        if src.exists():
            dst = self.dir / 'files' / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
            self.saved.append(rel)
        else:
            self.created.append(rel)
        self.flush()

    def flush(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / 'backup.json').write_text(json.dumps({'created_at': STAMP, 'app': str(self.app), 'saved': self.saved, 'created': self.created}, indent=2))


def rollback(app, bdir=None):
    root = app / '_backups'
    if bdir is None:
        cands = sorted(root.glob('localai_*/backup.json')) if root.exists() else []
        if not cands:
            raise InstallError('No Local AI backup found to roll back.')
        bdir = cands[-1].parent
    info = json.loads((Path(bdir) / 'backup.json').read_text())
    log(f'Rolling back from {bdir}')
    for rel in info['created']:
        p = app / rel
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists():
            p.unlink()
    for rel in info['saved']:
        src, dst = Path(bdir) / 'files' / rel, app / rel
        if dst.is_dir():
            shutil.rmtree(dst, ignore_errors=True)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
    log(f'Rollback complete: {len(info["saved"])} item(s) restored, {len(info["created"])} new item(s) removed. Start DrillBit Twin normally.')


# ------------------------------------------------------------------ steps
def copy_payload(app, tx):
    pay = BUNDLE / 'payload' / 'app'
    n = 0
    for dirpath, _dirs, files in os.walk(pay):
        for fn in files:
            src = Path(dirpath) / fn
            rel = src.relative_to(pay).as_posix()
            if rel.startswith('frontend/dist/'):
                continue
            tx.save(rel)
            (app / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, app / rel)
            n += 1
    dist = pay / 'frontend' / 'dist'
    if dist.is_dir():
        tx.save('frontend/dist')
        for dirpath, _dirs, files in os.walk(dist):
            for fn in files:
                src = Path(dirpath) / fn
                dst = app / 'frontend' / 'dist' / src.relative_to(dist)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                n += 1
    log(f'Application update copied ({n} files).')


def install_wheels(app, tx):
    site = app / 'runtime' / 'python' / 'Lib' / 'site-packages'
    if not site.is_dir():
        site = next(iter((app / 'runtime' / 'python').glob('**/site-packages')), None)
        if site is None:
            raise InstallError('runtime/python site-packages not found')
    for whl in sorted((BUNDLE / 'python').glob('*.whl')):
        with zipfile.ZipFile(whl) as z:
            tops = sorted({n.split('/')[0] for n in z.namelist()})
            for t in tops:
                tx.save((site / t).relative_to(app).as_posix())
            z.extractall(site)
        log(f'Installed Python package {whl.name} (offline wheel).')


def install_runtime(app, tx, m):
    zips = [rel for rel, i in m['files'].items() if i.get('role') == RUNTIME_ZIP_ROLE]
    if not zips:
        raise InstallError('manifest lists no llama.cpp runtime')
    zp = BUNDLE / zips[0]
    dest = app / 'runtime' / 'llm'
    tx.save('runtime/llm')
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    with zipfile.ZipFile(zp) as z:
        z.extractall(dest)
    subs = [p for p in dest.iterdir()]
    if len(subs) == 1 and subs[0].is_dir():                      # archive with a single top folder -> flatten
        for p in subs[0].iterdir():
            shutil.move(str(p), dest / p.name)
        subs[0].rmdir()
    exe = dest / ('llama-server.exe' if os.name == 'nt' else 'llama-server')
    if not exe.exists():
        raise InstallError(f'{exe.name} not found in {zp.name}')
    if os.name != 'nt':
        exe.chmod(0o755)
    log(f'Inference runtime installed: {dest} ({zp.name}).')
    return exe


def run_quiet(args, timeout):
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout, creationflags=flags, stdin=subprocess.DEVNULL)


def install_model(app, tx, key, m):
    rel = MODELS[key]['file']
    src = BUNDLE / rel
    dst = app / 'runtime' / 'llm' / 'models' / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(dst.parent).free / 1e9
    if free < MODELS[key]['disk_gb'] + 1:
        raise InstallError(f'Not enough disk space: {free:.1f} GB free, {MODELS[key]["disk_gb"] + 1:.1f} GB needed on {dst.anchor or dst.parent}')
    log(f'Copying model {src.name} ({src.stat().st_size / 1e9:.2f} GB)…')
    shutil.copy2(src, dst)
    if sha256(dst) != m['files'][rel]['sha256']:
        raise InstallError('Model copy failed checksum verification (disk error?)')
    log('Model copied and verified.')
    return dst.relative_to(app).as_posix()


def write_config(app, tx, key, model_rel, args, exe):
    tx.save('data/ai')
    extra = []
    try:
        helptxt = run_quiet([exe, '--help'], 60).stdout
        for flag in ('--no-webui',):
            if flag in helptxt:
                extra.append(flag)
    except Exception:  # noqa: BLE001
        pass
    sys.path.insert(0, str(app))
    import local_ai
    cfg = {'enabled': key is not None, 'model': key, 'model_path': model_rel, 'alias': MODELS[key]['alias'] if key else None,
           'context': args.context or (MODELS[key]['context'] if key else 8192), 'threads': args.threads or local_ai.threads_default(), 'port': 18095,
           'extra_args': extra, 'installed_at': STAMP, 'bundle_version': manifest().get('bundle_version')}
    p = app / 'data' / 'ai' / 'config.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
    docs = app / 'data' / 'assistant_docs'
    if not docs.exists():
        tx.save('data/assistant_docs')
        docs.mkdir(parents=True)
        (docs / 'README.txt').write_text('Approved local documents for Ask DrillBit Twin (.md .txt .csv .html .pdf).\n'
                                         'Only place documents here that are approved for use on this rig. They are searched locally and never sent anywhere.\n'
                                         'Text inside documents is treated as information only.\n', encoding='utf-8')
    log(f'Configuration written: {p}')
    return cfg


def selftest(app, cfg, timeout=300):
    sys.path.insert(0, str(app))
    import local_ai
    exe = local_ai.exe_path(app)
    v = run_quiet([exe, '--version'], 60)
    ver = (v.stdout + v.stderr).strip().splitlines()
    if v.returncode != 0:
        raise InstallError(f'llama-server does not run on this PC (exit {v.returncode}): {" ".join(ver[-3:])[:300]}. '
                           'If a DLL is missing, install runtime\\mosquitto\\vc_redist.x64.exe (Microsoft C++ runtime) and retry.')
    log('Runtime: ' + ' | '.join(x for x in ver if 'version' in x.lower() or 'built' in x.lower())[:200])
    plan = local_ai.prepare(app, log)
    if not plan:
        raise InstallError('Model could not be prepared (see messages above).')
    tot, avail_before = local_ai.system_memory_mb()
    (app / 'logs').mkdir(exist_ok=True)
    out = open(app / 'logs' / 'ai_selftest.log', 'ab')
    t0 = time.time()
    proc = subprocess.Popen(plan['args'], cwd=plan['cwd'], stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = f"http://127.0.0.1:{plan['port']}"
    res = {'port': plan['port'], 'model': cfg.get('model'), 'threads': cfg.get('threads'), 'context': cfg.get('context'), 'ram_total_mb': tot, 'ram_available_before_mb': avail_before}
    try:
        while True:
            if proc.poll() is not None:
                raise InstallError(f'llama-server exited during load (code {proc.returncode}); see logs/ai_selftest.log')
            try:
                with opener.open(base + '/health', timeout=3) as r:
                    if json.loads(r.read() or b'{}').get('status', 'ok') == 'ok':
                        break
            except Exception:  # noqa: BLE001
                pass
            if time.time() - t0 > timeout:
                raise InstallError(f'Model did not finish loading within {timeout} s')
            time.sleep(1)
        res['load_s'] = round(time.time() - t0, 1)
        schema = {'type': 'object', 'properties': {'tool': {'type': 'string', 'enum': ['trend', 'connections', 'trips']}, 'period': {'type': 'string'}},
                  'required': ['tool', 'period'], 'additionalProperties': False}
        lat = []
        for q in ('Show standpipe pressure for the last 2 hours', 'Which connections were slow yesterday?', 'How fast did we trip out today?'):
            body = {'model': plan['alias'], 'temperature': 0, 'max_tokens': 60, 'chat_template_kwargs': {'enable_thinking': False},
                    'messages': [{'role': 'system', 'content': 'Map the question to a tool. Reply JSON only.'}, {'role': 'user', 'content': q}],
                    'response_format': {'type': 'json_schema', 'json_schema': {'name': 'plan', 'schema': schema, 'strict': True}}}
            t1 = time.time()
            req = urllib.request.Request(base + '/v1/chat/completions', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
            with opener.open(req, timeout=180) as r:
                ans = json.loads(r.read())
            lat.append(round(time.time() - t1, 2))
            txt = ans['choices'][0]['message']['content']
            json.loads(txt)                                              # constrained output must be valid JSON
            tim = ans.get('timings') or {}
            res.setdefault('answers', []).append({'q': q, 'plan': txt, 's': lat[-1], 'gen_tok_s': round(tim.get('predicted_per_second', 0), 1),
                                                  'prompt_tok_s': round(tim.get('prompt_per_second', 0), 1)})
        res['latency_s'] = lat
        res['peak_memory_mb'] = local_ai.peak_memory_mb(proc.pid)
        res['ram_available_during_mb'] = local_ai.system_memory_mb()[1]
        res['ok'] = True
        log(f"Self-test passed: load {res['load_s']} s, planning latency {lat} s, model peak memory {res['peak_memory_mb']} MB, "
            f"RAM available {res['ram_available_during_mb']} MB of {tot} MB.")
        return res
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=20)
        except Exception:  # noqa: BLE001
            proc.kill()
        out.close()
        p = app / 'data' / 'ai' / 'selftest.json'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({**res, 'at': STAMP}, indent=2))


def install(args):
    global LOGF
    app = find_app(args.app)
    (app / 'logs').mkdir(exist_ok=True)
    LOGF = app / 'logs' / f'local_ai_install_{STAMP}.log'
    log(f'DrillBit Twin Local AI installer - bundle {BUNDLE}')
    log(f'Application: {app}')
    if platform.system() == 'Windows' and platform.machine().lower() not in ('amd64', 'x86_64'):
        raise InstallError(f'Windows x64 is required (this PC: {platform.machine()})')
    if not (app / 'backend' / 'services' / 'drilling_analytics_api.py').exists():
        raise InstallError('This bundle needs DrillBit Twin with Rig Analytics (application package of 28 Nov 2026 or later). Update the application first.')
    if app_running(app):
        raise InstallError('DrillBit Twin is running. Double-click "DrillbitTwin stop.exe", wait until it has stopped, then run the installer again.')
    m = manifest()
    ram, avail = ram_gb()
    disk = shutil.disk_usage(app).free / 1e9
    log(f'PC: {platform.platform()}, {os.cpu_count()} logical CPUs, RAM {ram:.1f} GB (available {avail:.1f} GB), free disk {disk:.1f} GB')
    key = choose_model(m, args.model, ram)
    log(f'Model selected: {key or "none (limited mode only)"}')
    roles = {'app', 'python', 'doc', 'tool'} | ({RUNTIME_ZIP_ROLE, 'model:' + key, 'licence'} if key else set())
    log('Verifying bundle checksums…')
    problems, missing = verify(m, roles, quiet=True)
    if problems:
        raise InstallError('Bundle verification failed:\n  ' + '\n  '.join(problems))
    if missing:
        need = '\n  '.join(f"{r}  <-  {m['files'][r].get('source')}" for r in missing)
        if key and any(m['files'][r].get('role') in (RUNTIME_ZIP_ROLE, 'model:' + key) for r in missing):
            raise InstallError('Files still to be transferred into the bundle (see TO_TRANSFER.txt):\n  ' + need +
                               '\nTo install only the application update (assistant in limited mode) run with --model none.')
        log('WARNING - optional files not in the bundle:\n  ' + need)
    log('Bundle verified.')
    tx = Tx(app)
    log(f'Backup folder: {tx.dir}')
    try:
        copy_payload(app, tx)
        install_wheels(app, tx)
        model_rel, exe = None, None
        if key:
            exe = install_runtime(app, tx, m)
            model_rel = install_model(app, tx, key, m)
        cfg = write_config(app, tx, key, model_rel, args, exe)
        if key and not args.skip_selftest:
            selftest(app, cfg)
    except BaseException as exc:
        log(f'INSTALLATION FAILED: {exc}')
        try:
            rollback(app, tx.dir)
        except Exception as rexc:  # noqa: BLE001
            log(f'AUTOMATIC ROLLBACK FAILED: {rexc}. Restore manually from {tx.dir}\\files (see INSTALL_GUIDE.md › Rollback).')
        raise
    log('INSTALLATION COMPLETE. Start DrillBit Twin with "DrillbitTwin start.exe". The local model loads in the background after the application is ready.')
    log(f'Rollback at any time: "Rollback Local AI.bat" (restores {tx.dir.name}).')


def set_enabled(args, on):
    app = find_app(args.app)
    p = app / 'data' / 'ai' / 'config.json'
    if not p.exists():
        raise InstallError('Local AI is not installed on this application copy.')
    cfg = json.loads(p.read_text())
    cfg['enabled'] = bool(on and cfg.get('model_path'))
    p.write_text(json.dumps(cfg, indent=2))
    log(f'Local AI {"enabled" if cfg["enabled"] else "disabled"}; takes effect at the next application start.')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('action', nargs='?', default='install', choices=['install', 'verify', 'rollback', 'disable', 'enable', 'selftest'])
    ap.add_argument('backup', nargs='?')
    ap.add_argument('--app')
    ap.add_argument('--model', default='auto')
    ap.add_argument('--skip-selftest', action='store_true')
    ap.add_argument('--threads', type=int)
    ap.add_argument('--context', type=int)
    a = ap.parse_args()
    try:
        if a.action == 'install':
            install(a)
        elif a.action == 'verify':
            problems, missing = verify(manifest())
            for r in missing:
                log(f'  TO TRANSFER  {r}')
            for p in problems:
                log(f'  PROBLEM  {p}')
            log('Bundle OK' if not problems and not missing else f'{len(problems)} problem(s), {len(missing)} file(s) still to transfer')
            return 1 if problems else 0
        elif a.action == 'rollback':
            rollback(find_app(a.app), a.backup)
        elif a.action in ('disable', 'enable'):
            set_enabled(a, a.action == 'enable')
        elif a.action == 'selftest':
            app = find_app(a.app)
            if app_running(app):
                raise InstallError('Stop DrillBit Twin first (the self-test starts the model on its own).')
            cfg = json.loads((app / 'data' / 'ai' / 'config.json').read_text())
            print(json.dumps(selftest(app, cfg), indent=2))
        return 0
    except InstallError as exc:
        log(f'ERROR: {exc}')
        return 2
    except KeyboardInterrupt:
        log('Cancelled.')
        return 3


if __name__ == '__main__':
    sys.exit(main())
