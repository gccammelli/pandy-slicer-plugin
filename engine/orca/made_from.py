#!/usr/bin/env python3
"""What the engine and its libraries were built from. The build scripts keep a record in each build folder, so that nothing
left from another release, image or version of the scripts is built on, sliced with or packaged.

    made_from.py start deps|engine ARCH    before building: empties the folder unless it is a finished build of the same
    made_from.py done deps|engine ARCH     after building
    made_from.py check deps|engine ARCH    refuses a folder that isn't finished, or from something else"""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RECORD = 'pandy-made-from.json'
MATHS = 'build/glibc/libpandy-x86libm.a'  # linked into the phone build, and not seen by its build system
# Everything in engine/ counts, except what only checks, packages or explains; for the libraries also what only the engine uses.
NOT_BUILT_FROM = {'orca/smoke.py', 'orca/phone-smoke.py', 'orca/reference.py', 'orca/package.py', 'orca/checkout.py', 'orca/source.json'}
ENGINE_ONLY = {'orca/build-engine.sh', 'orca/engine.cmake', 'orca/overlay.cmake', 'orca/gen_traps.py', 'orca/headless.c', 'orca/headers.py'}


def inputs(what, arch, root=ROOT):
    """One SHA-256 over the pinned commit, [arch] and every file that decides how [what] is built."""
    engine = root / 'engine'
    left_out = NOT_BUILT_FROM | (ENGINE_ONLY if what == 'deps' else set())
    entries = [json.loads((engine / 'orca/source.json').read_text())['commit'], arch]
    for path in sorted(engine.rglob('*')):
        name = path.relative_to(engine)
        if path.is_file() and path.suffix != '.md' and not {'tests', '__pycache__'} & set(name.parts) and name.as_posix() not in left_out:
            entries.append(f'{hashlib.sha256(path.read_bytes()).hexdigest()} {name.as_posix()}')
    return hashlib.sha256('\n'.join(entries).encode()).hexdigest()


def product(what, folder):
    """The SHA-256 of the engine; the libraries are thousands of files, which only their own build writes to."""
    return hashlib.sha256((folder / 'pandy-engine').read_bytes()).hexdigest() if what == 'engine' else None


def recorded(folder):
    try:
        record = json.loads((folder / RECORD).read_text())
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError):
        return {}


def finished(what, folder, now):
    record = recorded(folder)
    try:
        return record.get('done') is True and record.get('inputs') == now and record.get('sha256') == product(what, folder)
    except OSError:  # no engine, or none that can be read
        return False


def start(what, arch, root=ROOT):
    """A build that was broken off isn't continued, nor one whose engine was replaced: the build system takes a file for
    done if it is newer than what it is made from, also half a file or another one."""
    folder = root / 'build/orca' / arch / what
    now = inputs(what, arch, root)
    if not finished(what, folder, now):
        if folder.exists():
            print(f'{folder} is not a finished build of the same: building it anew.', flush=True)
            (folder / RECORD).unlink(missing_ok=True)  # first: a folder that is only half emptied has none
            shutil.rmtree(folder)
        if what == 'engine' and arch == 'aarch64':  # Bambu Studio's phone build uses it too
            (root / MATHS).unlink(missing_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / RECORD).write_text(json.dumps({'inputs': now, 'done': False}) + '\n')


def done(what, arch, root=ROOT):
    folder = root / 'build/orca' / arch / what
    now = inputs(what, arch, root)
    if recorded(folder).get('inputs') != now:
        raise SystemExit(f'What {folder} is built from changed during the build. Build it again.')
    (folder / RECORD).write_text(json.dumps({'inputs': now, 'done': True, 'sha256': product(what, folder)}) + '\n')


def copy_engine(arch, *targets, root=ROOT):
    """Copies the engine, if its record matches, and returns its SHA-256: that of the record and of every copy."""
    checked = check('engine', arch, root)
    for target in targets:
        shutil.copy2(root / 'build/orca' / arch / 'engine/pandy-engine', target)
        if hashlib.sha256(target.read_bytes()).hexdigest() != checked:
            raise SystemExit(f'The engine changed while it was copied to {target}.')
    return checked


def check(what, arch, root=ROOT):
    """Returns the engine's SHA-256."""
    folder = root / 'build/orca' / arch / what
    if not finished(what, folder, inputs(what, arch, root)):
        raise SystemExit(f'{folder} is not a finished build of the pinned Orca with the current scripts and image; run engine/orca/build-{what}.sh {arch}.')
    return recorded(folder)['sha256']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('step', choices=('start', 'done', 'check'))
    parser.add_argument('what', choices=('deps', 'engine'))
    parser.add_argument('arch', choices=('x86_64', 'aarch64'))
    args = parser.parse_args()
    {'start': start, 'done': done, 'check': check}[args.step](args.what, args.arch)
