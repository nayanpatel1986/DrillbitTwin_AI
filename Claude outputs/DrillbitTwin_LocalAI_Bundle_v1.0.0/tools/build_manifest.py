"""Builds manifest.json for the Local AI bundle: SHA-256 of every included file, plus the files still to be transferred
(with their official source, licence, version and published checksum). Run from the bundle folder:  python tools/build_manifest.py"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

B = Path(__file__).resolve().parent.parent
VERSION = '1.0.0'
TO_TRANSFER = {
    'runtime/llama-b11669-bin-win-cpu-x64.zip': {
        'role': 'llama-runtime', 'name': 'llama.cpp llama-server, Windows x64 CPU build', 'version': 'b11669', 'licence': 'MIT',
        'source': 'https://github.com/ggml-org/llama.cpp/releases/download/b11669/llama-b11669-bin-win-cpu-x64.zip',
        'release_page': 'https://github.com/ggml-org/llama.cpp/releases/tag/b11669', 'size': '18.6 MB (as listed on the release page)',
        'sha256': '37b3efcf962847ca869745fd4ccf7f5e7e8dacfeff9fa3523b4ca8cdc66d632b'},
    'models/Qwen3-4B-Q4_K_M.gguf': {
        'role': 'model:qwen3-4b', 'name': 'Qwen3-4B, GGUF Q4_K_M (official Qwen release)', 'version': 'Qwen/Qwen3-4B-GGUF main', 'licence': 'Apache-2.0',
        'source': 'https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf',
        'release_page': 'https://huggingface.co/Qwen/Qwen3-4B-GGUF', 'size': '2.5 GB (as listed)',
        'sha256': '7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5'},
    'models/qwen2.5-1.5b-instruct-q4_k_m.gguf': {
        'role': 'model:qwen2.5-1.5b', 'name': 'Qwen2.5-1.5B-Instruct, GGUF Q4_K_M (official Qwen release) - for PCs with 8-11 GB RAM', 'version': 'Qwen/Qwen2.5-1.5B-Instruct-GGUF main',
        'licence': 'Apache-2.0', 'source': 'https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf',
        'release_page': 'https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF', 'size': '1.12 GB (as listed)',
        'sha256': '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e'},
    'licenses/Qwen3-4B-GGUF_LICENSE.txt': {
        'role': 'licence', 'name': 'Licence file of the Qwen3-4B-GGUF repository', 'licence': 'Apache-2.0',
        'source': 'https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/main/LICENSE', 'size': '~11 KB', 'sha256': None},
    'licenses/Qwen2.5-1.5B-Instruct-GGUF_LICENSE.txt': {
        'role': 'licence', 'name': 'Licence file of the Qwen2.5-1.5B-Instruct-GGUF repository', 'licence': 'Apache-2.0',
        'source': 'https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/LICENSE', 'size': '~11 KB', 'sha256': None},
}
ROLES = [('payload/', 'app'), ('python/', 'python'), ('tools/', 'tool'), ('licenses/', 'licence')]


def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def main():
    files = {}
    for dp, _d, fns in os.walk(B):
        for fn in fns:
            p = Path(dp) / fn
            rel = p.relative_to(B).as_posix()
            if rel == 'manifest.json' or '__pycache__' in rel or rel in TO_TRANSFER:
                continue
            role = next((r for pre, r in ROLES if rel.startswith(pre)), 'doc')
            files[rel] = {'status': 'included', 'role': role, 'sha256': sha(p), 'bytes': p.stat().st_size}
    for rel, info in TO_TRANSFER.items():
        present = (B / rel).exists()
        files[rel] = {**info, 'status': 'to_transfer', 'present_now': present}
    m = {'bundle': 'DrillBit Twin Local AI offline bundle', 'bundle_version': VERSION, 'built_at': time.strftime('%Y-%m-%d %H:%M'),
         'requires_application': 'DrillBit Twin Windows Offline package with Rig Analytics (28 Nov 2026 or later)',
         'network_required': False, 'files': dict(sorted(files.items()))}
    (B / 'manifest.json').write_text(json.dumps(m, indent=2), encoding='utf-8')
    print(f"manifest.json: {sum(1 for f in files.values() if f['status'] == 'included')} included, {len(TO_TRANSFER)} to transfer")


if __name__ == '__main__':
    sys.exit(main())
