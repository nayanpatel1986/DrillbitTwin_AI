"""Make a clean first-install ZIP without test databases, logs, or machine-bound shortcuts."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from zoneinfo import ZoneInfo

root = Path(sys.argv[1]).resolve()
source_root = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
source_counts = {}
if source_root:
    for folder in ('frontend', 'backend'):
        count = 0
        for original in (source_root / folder).rglob('*'):
            if not original.is_file():
                continue
            relative = original.relative_to(source_root)
            packaged = root / relative
            if not packaged.is_file():
                raise RuntimeError('Missing project file: ' + str(relative))
            if original.suffix != '.pyc' and sha256(original.read_bytes()).digest() != sha256(packaged.read_bytes()).digest():
                raise RuntimeError('Project file differs: ' + str(relative))
            count += 1
        source_counts[folder] = count
stamp = datetime.now(ZoneInfo('Asia/Kolkata')).strftime('%Y-%m-%d_%H-%M-%S')
destination = root.parent / f'DrillbitTwin_Windows_Offline_{stamp}.zip'
skip_roots = {'data', 'logs', '__pycache__'}
skip_pg = {'pgAdmin 4', 'StackBuilder', 'doc', 'include'}
files = []
for path in sorted(root.rglob('*')):
    if not path.is_file():
        continue
    relative = path.relative_to(root)
    is_project = relative.parts[0] in {'frontend', 'backend'}
    if relative.parts[0] in skip_roots or ('__pycache__' in relative.parts and not is_project):
        continue
    if relative.parts[:2] == ('backend', 'data'):
        continue  # runtime sync queue/state is machine data, not application code
    if len(relative.parts) > 2 and relative.parts[:2] == ('runtime', 'pgsql') and relative.parts[2] in skip_pg:
        continue
    if (relative.suffix.lower() in {'.lnk', '.pyc'} and not is_project) or relative.name == 'package-manifest.json':
        continue
    if relative.parts[:3] == ('runtime', 'nginx', 'logs'):
        continue
    if relative.as_posix() == 'runtime/nginx/conf/nginx.conf':
        continue  # regenerated relative to the extracted folder on every start
    files.append((path, relative))
manifest = {'built_at_india': stamp, 'platform': 'windows-amd64', 'source_file_counts': source_counts, 'docker_required': False,
            'wsl_required': False, 'files': {}}
with ZipFile(destination, 'x', compression=ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
    for path, relative in files:
        manifest['files'][relative.as_posix()] = sha256(path.read_bytes()).hexdigest()
        archive.write(path, 'DrillbitTwin_Windows_Offline/' + relative.as_posix())
    # nginx requires an existing logs directory, even on the first run.
    archive.writestr('DrillbitTwin_Windows_Offline/runtime/nginx/logs/', '')
    archive.writestr('DrillbitTwin_Windows_Offline/package-manifest.json', json.dumps(manifest, indent=2))
with ZipFile(destination) as archive:
    broken = archive.testzip()
    if broken:
        raise RuntimeError('ZIP verification failed: ' + broken)
digest = sha256()
with destination.open('rb') as stream:
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        digest.update(block)
destination.with_suffix('.zip.sha256.txt').write_text(digest.hexdigest() + '  ' + destination.name + '\n')
print(json.dumps({'zip': str(destination), 'bytes': destination.stat().st_size,
                  'files': len(files), 'sha256': digest.hexdigest()}, indent=2))
