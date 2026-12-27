"""Offline generation builder and read-only Q broker."""
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).parent))
import q_brain_vectors as vectors
import q_brain_server as server


def build():
    def run(args):
        print(args.split()[0], flush=True)
        return subprocess.run(['/gbrain', *args.split()], capture_output=True,
                              stdin=subprocess.DEVNULL, check=True, timeout=420).stdout

    run('init --pglite --non-interactive --db-only --embedding-model llama-server:all-MiniLM-L6-v2 --embedding-dimensions 384')
    run('config set maintenance.auto false')
    run('transcripts archive off')
    info = json.loads(run('import /brain/pages --no-embed --workers 1 --json'))
    if info['errors'] or info['imported'] != len(json.loads(Path('manifest.json').read_bytes())):
        raise RuntimeError('incomplete import')
    run('dream --phase backlinks --phase extract --phase embed --phase orphans --json')
    stats = json.loads(run('stats --json'))
    print(stats, flush=True)
    if (stats['page_count'] != info['imported'] or not stats['chunk_count']
            or stats['chunk_count'] != stats['embedded_count']):
        raise RuntimeError('incomplete index')
    Path('ready.json').write_text(json.dumps(stats))


if __name__ == '__main__':
    os.umask(0o077)
    endpoint = vectors.start('/enc')
    if sys.argv[1] == 'build':
        build()
    else:
        server.serve(Path('/brain'), Path('/brain/ipc'), hybrid=True)
