"""What an earlier release or a broken-off run left in the workspace must not be used for the pinned release."""
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ORCA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORCA))
import checkout
import reference

APPIMAGE = '''#!/bin/sh
mkdir -p squashfs-root/resources && cd squashfs-root && echo run > AppRun && chmod 755 AppRun && ln -s AppRun start
echo one > resources/one
[ -e ../full ] || echo two > resources/two
'''
# On a disk with room for three files: every extraction goes on without an error, and leaves empty what doesn't fit.
SMALL_DISK = '''#!/bin/sh
disk=$(dirname "$0")
mkdir squashfs-root && cd squashfs-root
for name in one two; do
  [ $(find "$disk" -name one -size +0 -o -name two -size +0 | wc -l) -lt ROOM ] && echo $name > $name || : > $name
done
'''


@pytest.fixture
def archive(tmp_path):
    folder = tmp_path / 'reference'
    folder.mkdir()
    (folder / 'OrcaSlicer.AppImage').write_text(APPIMAGE)
    return folder / 'OrcaSlicer.AppImage'


def relink(link):
    link.unlink()
    link.symlink_to('resources/one')


DAMAGE = {
    'a file is missing': lambda root: (root / 'resources/two').unlink(),
    'a file is from another release': lambda root: (root / 'resources/two').write_text('2.5.4\n'),
    'a file too many': lambda root: (root / 'resources/three').touch(),
    'another link': lambda root: relink(root / 'start'),
    'a program that cannot run': lambda root: (root / 'AppRun').chmod(0o644),
}


@pytest.mark.parametrize('kind', DAMAGE)
def test_a_damaged_extraction_is_refused_and_made_anew(archive, kind):
    whole = reference.checksum(archive)
    root = reference.extract(archive, whole)
    reference.verify(root, whole)
    DAMAGE[kind](root)
    with pytest.raises(SystemExit, match='not the pinned official Orca'):
        reference.verify(root, whole)
    assert reference.tree(reference.extract(archive, whole)) == whole


def test_an_extraction_that_stopped_halfway_is_refused(archive):
    whole = reference.checksum(archive)
    (archive.parent / 'full').touch()  # the stand-in leaves a file out and reports success, as an AppImage does on a full disk
    with pytest.raises(SystemExit, match='Is the disk full'):
        reference.extract(archive, whole)


@pytest.mark.parametrize('room', [0, 1, 2, 3, 4])
def test_no_checksum_from_a_disk_that_is_too_small(archive, room, monkeypatch):
    """Also where both extractions would stop at the same place, had the second the same room as the first."""
    archive.write_text(SMALL_DISK.replace('ROOM', str(room)))
    if room == 0:
        monkeypatch.setattr(shutil, 'disk_usage', lambda _: SimpleNamespace(free=0))
    if room == 4:
        reference.checksum(archive)
    else:
        with pytest.raises(SystemExit, match='disk (is )?full'):
            reference.checksum(archive)
    assert [p.name for p in archive.parent.iterdir()] == [archive.name]


@pytest.mark.parametrize('enough', [0, 1, 2])
def test_no_checksum_if_there_was_too_little_room_at_any_time(archive, enough, monkeypatch):
    """Also if both extractions agree: a large file may have been left out, and room for small ones be left."""
    room = iter([10 ** 9] * enough + [archive.stat().st_size - 1])
    monkeypatch.setattr(shutil, 'disk_usage', lambda _: SimpleNamespace(free=next(room)))
    with pytest.raises(SystemExit, match='disk is full'):
        reference.checksum(archive)


def test_the_checksum_does_not_depend_on_the_umask(archive):
    before = os.umask(0o022)
    try:
        open_, _ = reference.checksum(archive), os.umask(0o077)
        assert reference.checksum(archive) == open_
    finally:
        os.umask(before)


@pytest.mark.parametrize('left', ['copy', 'link', 'broken link', 'nothing'])
def test_the_package_uses_the_pinned_resources_whatever_was_there(tmp_path, left):
    pinned, old, package = tmp_path / 'pinned', tmp_path / 'old', tmp_path / 'package'
    for folder, release in ((pinned, '2.5.5'), (old, '2.5.4')):
        folder.mkdir()
        (folder / 'release').write_text(release)
    package.mkdir()
    if left == 'copy':  # package.py makes one
        shutil.copytree(old, package / 'resources')
    elif left != 'nothing':
        (package / 'resources').symlink_to(old if left == 'link' else tmp_path / 'gone')
    reference.link_resources(package, pinned)
    assert (package / 'resources/release').read_text() == '2.5.5'
    assert (old / 'release').read_text() == '2.5.4'


def git(folder, *args):
    return subprocess.run(['git', '-C', folder, '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                          check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def source(tmp_path):
    """A checkout with a commit for each of two releases, on the second."""
    folder = tmp_path / 'third_party/orcaslicer'
    folder.mkdir(parents=True)
    git(folder, 'init', '-q')
    commits = []
    for release in ('2.5.4', '2.5.5'):
        (folder / 'version').write_text(release)
        git(folder, 'add', '.')
        git(folder, 'commit', '-qm', release)
        commits.append(git(folder, 'rev-parse', 'HEAD'))
    return folder, commits


def test_another_commit_or_a_change_in_the_checkout_is_refused(source):
    folder, (old, pinned) = source
    checkout.verify(folder, pinned)
    (folder / 'version').write_text('changed')
    with pytest.raises(SystemExit, match='has changes'):
        checkout.verify(folder, pinned)
    git(folder, 'checkout', '-qf', old)
    with pytest.raises(SystemExit, match=f'is {old}; expected {pinned}'):
        checkout.verify(folder, pinned)
    with pytest.raises(SystemExit, match='not an Orca checkout'):
        checkout.verify(folder.parent, pinned)


def test_a_clone_that_was_broken_off_is_refused_with_what_to_do(tmp_path):
    git(tmp_path, 'init', '-q')
    with pytest.raises(SystemExit, match='has no commit; remove it'):
        checkout.verify(tmp_path, 'any')


@pytest.mark.parametrize('script, arguments', [('shared/src/androidUnitTest/resources/generate-orca-parity.py', []),
                                               ('engine/orca/smoke.py', ['reference', '--case', 'cube'])])
def test_the_fixture_and_the_plates_refuse_another_checkout(tmp_path, source, script, arguments):
    """The scripts themselves, in a workspace whose checkout is one release behind."""
    folder, (old, pinned) = source
    git(folder, 'checkout', '-q', old)
    root = ORCA.parents[1]
    for path in ('engine/orca/reference.py', 'engine/orca/checkout.py', script):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / path, tmp_path / path)
    (tmp_path / 'equivalence').symlink_to(root / 'equivalence')
    lock = json.loads((ORCA / 'source.json').read_text())
    (tmp_path / 'engine/orca/source.json').write_text(json.dumps({**lock, 'commit': pinned}))
    run = subprocess.run([sys.executable, '-B', tmp_path / script, *arguments], capture_output=True, text=True)
    assert run.returncode and f'is {old}; expected {pinned}' in run.stderr


# ---- the official run of a case

STUBS = {  # instead of the real presets and models; compare.py is the real one
    '__init__': '',
    'profiles': 'def Presets(folder): return folder\n',
    'safety': 'def problems(file): return []\n',
    'cases': """
import json, zipfile
def plate(*models, overrides=None): return list(models)
def materialise(case, folder):
    folder.mkdir(parents=True)
    for name in ('machine', 'process', 'filament1'):
        (folder / f'{name}.json').write_text(json.dumps({'name': name}))
    (folder / 'case.json').write_text(json.dumps(case))
    with zipfile.ZipFile(folder / 'model.3mf', 'w') as z:
        z.writestr('3D/3dmodel.model', 'a cube')
    return []
"""}
SLICER = f"""#!{sys.executable}
import hashlib, json, sys, zipfile
from pathlib import Path
out = Path(sys.argv[sys.argv.index('--outputdir') + 1])
gcode = b'; generated by OrcaSlicer 2.5.5 on 2026-12-29 at 08:07:01\\nG1 X1\\n'
with zipfile.ZipFile(out / 'out.gcode.3mf', 'w') as z:
    z.writestr('Metadata/plate_1.gcode', gcode)
    z.writestr('Metadata/plate_1.gcode.md5', hashlib.md5(gcode).hexdigest())
(out / 'result.json').write_text(json.dumps(dict(return_code=0, warnings=[])))
Path('00000.log').write_text(str(out))
"""
GENERATE = 'shared/src/androidUnitTest/resources/generate-orca-parity.py'


def program(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


@pytest.fixture
def workspace(tmp_path, source):
    """A workspace in which smoke.py runs as it is, with small stand-ins for the slicers and the image check."""
    folder, (_, pinned) = source
    root = ORCA.parents[1]
    for path in ('engine/orca/reference.py', 'engine/orca/checkout.py', 'engine/orca/smoke.py', 'engine/orca/phone-smoke.py', GENERATE):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / path, tmp_path / path)
    package = tmp_path / 'equivalence/pandy_equiv'
    package.mkdir(parents=True)
    for name, text in STUBS.items():
        (package / f'{name}.py').write_text(text)
    shutil.copy2(root / 'equivalence/pandy_equiv/compare.py', package)
    program(tmp_path / 'engine/orca/docker/check.sh', '#!/bin/sh\n')
    official = tmp_path / 'build/orca/reference/squashfs-root'
    (official / 'resources/profiles').mkdir(parents=True)
    program(official / 'AppRun', SLICER)
    program(tmp_path / 'build/orca/x86_64/engine/pandy-engine', SLICER)
    lock = json.loads((ORCA / 'source.json').read_text())
    lock |= {'tag': 'v2.5.5', 'commit': pinned, 'reference': lock['reference'] | {'extracted_sha256': reference.tree(official)}}
    (tmp_path / 'engine/orca/source.json').write_text(json.dumps(lock))
    return tmp_path


def script(workspace, path, *arguments):
    return subprocess.run([sys.executable, '-B', workspace / path, *arguments], capture_output=True, text=True)


def smoke(workspace, runner):
    return script(workspace, 'engine/orca/smoke.py', runner, '--case', 'cube')


def edit(path, **changes):
    path.write_text(json.dumps(json.loads(path.read_text()) | changes))


def gcode(*plates, also_record=False):
    """The reference with other plates: (name, text), or a name alone to keep that one."""
    def spoil(cube):
        file = cube / 'reference/out.gcode.3mf'
        with zipfile.ZipFile(file) as z:
            held = {p: z.read(p) if isinstance(p, str) else p[1].encode() for p in plates}
        with zipfile.ZipFile(file, 'w') as z:
            z.writestr('Metadata/slice_info.config', '')
            for p, text in held.items():
                z.writestr(p if isinstance(p, str) else p[0], text)
        if also_record:
            edit(cube / 'reference/validation.json', raw_gcode_sha256={})
    return spoil


def broken_inside(cube):
    """A ZIP whose list of files is whole, but not the plate in it."""
    file = cube / 'reference/out.gcode.3mf'
    file.write_bytes(file.read_bytes().replace(b'G1 X1', b'G1 X2', 1))


def without(key):
    def spoil(cube):
        file = cube / 'reference/validation.json'
        file.write_text(json.dumps({k: v for k, v in json.loads(file.read_text()).items() if k != key}))
    return spoil


def record(text):
    return lambda cube: (cube / 'reference/validation.json').write_text(text)


ONE, TWO = 'Metadata/plate_1.gcode', 'Metadata/plate_2.gcode'
OTHER = 'not the G-code its run recorded'
STALE = {
    'another official build': (lambda cube: edit(cube / 'reference/validation.json', program_sha256='0' * 64), 'not from the pinned official Orca'),
    'an old record': (without('program_sha256'), 'not from the pinned official Orca'),
    'another version': (lambda cube: edit(cube / 'reference/validation.json', orca_versions=['2.5.4']), 'not from the pinned official Orca'),
    'a refused job': (lambda cube: edit(cube / 'reference/validation.json', ok=False), 'did not accept'),
    'other G-code': (gcode((ONE, 'G1 X2')), OTHER),
    'an extra plate': (gcode(ONE, (TWO, 'G1 X2')), OTHER),
    'a missing plate': (gcode(), OTHER),
    'another plate instead': (gcode((TWO, 'G1 X2')), OTHER),
    'no plates, and none on record': (gcode(also_record=True), OTHER),
    'not a ZIP': (lambda cube: (cube / 'reference/out.gcode.3mf').write_text('broken'), OTHER),
    'a ZIP that is cut off': (lambda cube: os.truncate(cube / 'reference/out.gcode.3mf', 80), OTHER),
    'a ZIP that is broken inside': (broken_inside, OTHER),
    'a record without plates': (without('raw_gcode_sha256'), OTHER),
    'a record without inputs': (without('input_sha256'), 'changed since the official run'),
    'a record without versions': (without('orca_versions'), 'not from the pinned official Orca'),
    'a record without a verdict': (without('ok'), 'did not accept'),
    'an empty record': (record(''), 'is broken'),
    'a record that is cut off': (record('{"ok": tr'), 'is broken'),
    'a record that is something else': (record('[]'), 'is broken'),
    'no record': (lambda cube: (cube / 'reference/validation.json').unlink(), 'has not sliced'),
    'no G-code': (lambda cube: (cube / 'reference/out.gcode.3mf').unlink(), 'has not sliced'),
}


@pytest.mark.parametrize('kind', STALE)
def test_an_official_run_that_is_not_the_pinned_releases_is_refused(workspace, kind):
    assert smoke(workspace, 'reference').returncode == 0
    run = smoke(workspace, 'engine')
    assert run.returncode == 0, run.stderr
    spoil, message = STALE[kind]
    spoil(workspace / 'build/orca/smoke/cube')
    for run in (smoke(workspace, 'engine'), script(workspace, GENERATE),
                script(workspace, 'engine/orca/phone-smoke.py', '--serial', 'none')):
        assert run.returncode and message in run.stderr and 'Run smoke.py reference --case cube' in run.stderr


def test_an_official_run_with_other_inputs_is_refused(workspace):
    assert smoke(workspace, 'reference').returncode == 0
    stubs = workspace / 'equivalence/pandy_equiv/cases.py'
    before = stubs.read_text()
    stubs.write_text(before.replace('a cube', 'another cube'))  # the case has changed since
    run = smoke(workspace, 'engine')
    assert run.returncode and 'model.3mf of cube changed since the official run' in run.stderr
    run = script(workspace, 'engine/orca/phone-smoke.py', '--serial', 'none')
    assert run.returncode and 'model.3mf of cube changed since the official run' in run.stderr
    stubs.write_text(before)
    assert smoke(workspace, 'engine').returncode == 0
    (workspace / 'build/orca/smoke/cube/input/process.json').write_text('{}')
    run = script(workspace, GENERATE)
    assert run.returncode and 'process.json of cube changed since the official run' in run.stderr


@pytest.mark.parametrize('spoil', [lambda job: (job / 'model.3mf').write_text('broken'), shutil.rmtree], ids=['a broken model', 'no inputs'])
def test_inputs_that_cannot_be_read_are_refused(workspace, spoil):
    assert smoke(workspace, 'reference').returncode == 0
    spoil(workspace / 'build/orca/smoke/cube/input')
    for run in (script(workspace, GENERATE), script(workspace, 'engine/orca/phone-smoke.py', '--serial', 'none')):
        assert run.returncode and 'model.3mf' in run.stderr and 'changed since the official run' in run.stderr


def test_a_model_counts_by_what_is_in_it(tmp_path):
    def job(day, model):
        with zipfile.ZipFile(tmp_path / 'model.3mf', 'w') as z:
            z.writestr(zipfile.ZipInfo('model', (2026, 12, day, 0, 0, 0)), model)
        return reference.inputs(tmp_path)
    assert job(1, 'cube') == job(2, 'cube') != job(2, 'ball')


def test_phone_smoke_refuses_another_checkout(workspace, source):
    assert smoke(workspace, 'reference').returncode == 0
    git(source[0], 'checkout', '-q', source[1][0])
    run = script(workspace, 'engine/orca/phone-smoke.py', '--serial', 'none')
    assert run.returncode and 'Refusing to change it' in run.stderr


# ---- the build image

@pytest.fixture
def image(tmp_path):
    """check.sh next to a Dockerfile, with a stand-in for Docker that has an image built from [built_from]."""
    shutil.copytree(ORCA / 'docker', tmp_path / 'docker')

    def check(built_from, *arguments, sudo='shift 5; exec "$@"'):
        if built_from is not None:
            (tmp_path / 'copy').write_text(built_from)
        # In place of the image's own files: only the path of the copy differs.
        program(tmp_path / 'bin/cat', f'#!/bin/sh\n[ "$1" = /etc/pandy-orca-Dockerfile ] && exec /bin/cat {tmp_path}/copy\nexec /bin/cat "$@"\n')
        program(tmp_path / 'bin/sudo', f'#!/bin/sh\n{sudo}\n')
        return subprocess.run([tmp_path / 'docker/check.sh', *arguments], capture_output=True, text=True,
                              env={**os.environ, 'PATH': f'{tmp_path}/bin:{os.environ["PATH"]}'})
    return check


DOCKERFILE = (ORCA / 'docker/Dockerfile').read_text()


@pytest.mark.parametrize('arguments', [['some-image'], []], ids=['from outside', 'from inside'])
@pytest.mark.parametrize('built_from, accepted', [
    (DOCKERFILE, True),
    (DOCKERFILE.replace('clang-18=1:18.1.3-1ubuntu1', 'clang-18=1:18.1.8-1'), False),  # the same day, another package
    (None, False)], ids=['the same', 'another package version', 'unknown'])
def test_an_image_from_another_dockerfile_is_refused(image, arguments, built_from, accepted):
    run = image(built_from, *arguments)
    assert (run.returncode == 0) == accepted, run.stderr
    assert accepted or "wasn't built from the current" in run.stderr


def test_the_reason_docker_gives_is_shown(image):
    run = image(DOCKERFILE, 'some-image', sudo='echo "sudo: a password is required" >&2; exit 1')
    assert run.returncode and 'a password is required' in run.stderr and 'Build it' not in run.stderr


def test_the_plates_and_the_eigen_test_check_the_image_they_run_in(workspace):
    program(workspace / 'engine/orca/docker/check.sh', '#!/bin/sh\necho "$# arguments, wrong image" >&2\nexit 1\n')
    (workspace / 'engine/orca/tests').mkdir()
    eigen = Path(shutil.copy2(ORCA / 'tests/eigen-parity.sh', workspace / 'engine/orca/tests'))
    for run in (*(smoke(workspace, runner) for runner in ('reference', 'engine', 'arm64')), subprocess.run(['bash', eigen], capture_output=True, text=True)):
        assert run.returncode and run.stderr == '0 arguments, wrong image\n'
    assert not (workspace / 'build/orca/smoke').exists() and not (workspace / 'build/orca/probe').exists()
