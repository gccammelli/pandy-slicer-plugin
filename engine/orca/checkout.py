#!/usr/bin/env python3
"""Fetch and verify the pinned Orca source without changing an existing checkout."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCK = json.loads((Path(__file__).parent / 'source.json').read_text())
SOURCE = ROOT / 'third_party/orcaslicer'


def verify(source=SOURCE, commit=LOCK['commit']):
    """Refuses a source tree that isn't [commit], or that has changes: left from another release, most likely."""
    if not (source / '.git').exists():
        raise SystemExit(f'{source} is not an Orca checkout; remove it if it exists, and run engine/orca/checkout.py.')
    head = subprocess.run(['git', '-C', str(source), 'rev-parse', '--verify', '-q', 'HEAD'], stdout=subprocess.PIPE, text=True)
    if head.returncode:  # a clone that was broken off
        raise SystemExit(f'{source} has no commit; remove it and run engine/orca/checkout.py.')
    actual = head.stdout.strip()
    if actual != commit:
        raise SystemExit(f'Orca checkout is {actual}; expected {commit}. Refusing to change it.')
    status = subprocess.run(['git', '-C', str(source), 'status', '--porcelain', '--untracked-files=all', '--ignored'], stdout=subprocess.PIPE, text=True)
    if status.returncode or status.stdout.strip():
        raise SystemExit('Orca checkout has changes or can\'t be read; refusing to use an unverified source tree.')


if __name__ == '__main__':
    if not SOURCE.exists():
        subprocess.run(['git', 'clone', '--depth', '1', '--branch', LOCK['tag'], LOCK['repository'], str(SOURCE)], check=True)
    verify()
    subprocess.run(['git', '-C', str(SOURCE), 'submodule', 'update', '--init', '--recursive', '--depth', '1'], check=True)
    print(f'OrcaSlicer {LOCK["tag"]}: {LOCK["commit"]}')
