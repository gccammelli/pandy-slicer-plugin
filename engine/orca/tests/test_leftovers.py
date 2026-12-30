"""What an earlier release or a broken-off run left in the workspace must not be used for the pinned release."""
import json
import os
import re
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
import made_from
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


def pinned(archive):
    """source.json's entry for [archive]."""
    return {'sha256': reference.digest(archive), 'extracted_sha256': reference.checksum(archive)}


def relink(link):
    link.unlink()
    link.symlink_to('resources/one')


DAMAGE = {
    'a file is missing': lambda root: (root / 'resources/two').unlink(),
    'a file is from another release': lambda root: (root / 'resources/two').write_text('2.5.4\n'),
    'a file too many': lambda root: (root / 'resources/three').touch(),
    'another link': lambda root: relink(root / 'start'),
    'a program that cannot run': lambda root: (root / 'AppRun').chmod(0o644),
    'a folder too many': lambda root: (root / 'more').mkdir(),
    'something that is no file': lambda root: os.mkfifo(root / 'pipe'),
    'a file that may not be read': lambda root: (root / 'resources/two').chmod(0),
    'a folder that may not be read': lambda root: (root / 'resources').chmod(0o300),
    'no word on where it is from': lambda root: (root.parent / reference.MADE_FROM).unlink(),
    'from another AppImage': lambda root: (root.parent / reference.MADE_FROM).write_text('0' * 64),
}


@pytest.mark.parametrize('kind', DAMAGE)
def test_a_damaged_extraction_is_refused_and_made_anew(archive, kind):
    pin = pinned(archive)
    root = reference.extract(archive, pin)
    reference.verify(root, pin)
    if 'may not be read' in kind and os.geteuid() == 0:
        pytest.skip('root may read everything')
    before = (root / 'AppRun').stat().st_ino
    assert (reference.extract(archive, pin) / 'AppRun').stat().st_ino == before  # a whole one is kept
    keep = (root / 'AppRun').open()  # so that its number isn't given out again
    DAMAGE[kind](root)
    if kind == 'a folder that may not be read':  # nor be emptied
        with pytest.raises(SystemExit, match='not the pinned official Orca'):
            reference.verify(root, pin)
        with pytest.raises(SystemExit, match='remove it yourself'):
            reference.extract(archive, pin)
        (root / 'resources').chmod(0o755)
        return
    with pytest.raises(SystemExit, match='not the pinned official Orca'):
        reference.verify(root, pin)
    assert (reference.extract(archive, pin) / 'AppRun').stat().st_ino != before
    keep.close()
    reference.verify(root, pin)


def test_a_new_appimage_with_the_old_checksum_of_its_content_is_refused(archive):
    """As when source.json names a release that was published again, and extracted_sha256 was forgotten."""
    old = pinned(archive)
    root = reference.extract(archive, old)
    archive.write_text(APPIMAGE.replace('echo one', 'echo new'))
    pin = old | {'sha256': reference.digest(archive)}
    for _ in range(2):
        with pytest.raises(SystemExit, match='not the pinned official Orca'):
            reference.verify(root, pin)
        with pytest.raises(SystemExit, match='not what source.json says'):
            reference.extract(archive, pin)


@pytest.mark.skipif(os.geteuid() == 0, reason='root may read everything')
def test_a_new_extraction_that_cannot_be_read_is_refused(archive):
    archive.write_text(APPIMAGE + 'chmod 0 resources/one\n')
    with pytest.raises(SystemExit, match='not what source.json says'):
        reference.extract(archive, {'sha256': reference.digest(archive), 'extracted_sha256': '0' * 64})


def test_without_the_checksum_of_its_content_an_appimage_is_refused(archive):
    """As in the middle of an update, before reference.py --checksum."""
    pin = pinned(archive)
    root = reference.extract(archive, pin)
    del pin['extracted_sha256']
    with pytest.raises(SystemExit, match='not the pinned official Orca'):
        reference.verify(root, pin)
    with pytest.raises(SystemExit, match='set extracted_sha256 to what reference.py --checksum prints'):
        reference.extract(archive, pin)


def test_only_the_pinned_appimage_is_extracted(archive):
    pin = pinned(archive)
    archive.write_text(APPIMAGE + '# another\n')
    with pytest.raises(SystemExit, match='OrcaSlicer.AppImage is not the pinned official Orca'):
        reference.extract(archive, pin)


def test_an_extraction_that_stopped_halfway_is_refused(archive):
    pin = pinned(archive)
    (reference.extract(archive, pin) / 'AppRun').unlink()  # there was a whole one before
    (archive.parent / 'full').touch()  # the stand-in leaves a file out and reports success, as an AppImage does on a full disk
    with pytest.raises(SystemExit, match='Is the disk full'):
        reference.extract(archive, pin)
    assert not (archive.parent / reference.MADE_FROM).exists()


@pytest.mark.parametrize('room', [0, 1, 2, 3, 4])
def test_no_checksum_from_a_disk_that_is_too_small(archive, room, monkeypatch):
    """Also where both extractions would stop at the same place, had the second the same room as the first."""
    archive.write_text(SMALL_DISK.replace('ROOM', str(room)))
    monkeypatch.setattr(shutil, 'disk_usage', lambda _: SimpleNamespace(free=room and 10 ** 9))
    if room == 4:
        reference.checksum(archive)
    else:
        with pytest.raises(SystemExit, match='disk (is too )?full'):
            reference.checksum(archive)
    assert [p.name for p in archive.parent.iterdir()] == [archive.name]


@pytest.mark.parametrize('enough', [0, 1, 2])
def test_no_checksum_if_there_was_too_little_room_at_any_time(archive, enough, monkeypatch):
    """Also if both extractions agree: a large file may have been left out, and room for small ones be left."""
    room = iter([10 ** 9] * enough + [5 * archive.stat().st_size - 1])  # a file can be larger than the whole AppImage
    monkeypatch.setattr(shutil, 'disk_usage', lambda _: SimpleNamespace(free=next(room)))
    with pytest.raises(SystemExit, match='disk is too full'):
        reference.checksum(archive)


def test_no_checksum_of_something_that_cannot_be_read(archive):
    archive.write_text('#!/bin/sh\ntrue\n')  # extracts nothing
    with pytest.raises(OSError):
        reference.checksum(archive)


def test_a_mistyped_option_does_nothing():
    run = subprocess.run([sys.executable, '-B', ORCA / 'reference.py', '--checksums'], capture_output=True, text=True)
    assert run.returncode and '[--checksum]' in run.stderr
    run = subprocess.run([sys.executable, '-B', ORCA / 'made_from.py', 'check', 'engine', 'arm64'], capture_output=True, text=True)
    assert run.returncode and 'invalid choice' in run.stderr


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
    if left != 'nothing':
        (package / 'pandy').mkdir(parents=True)
    if left == 'copy':  # package.py makes one
        shutil.copytree(old, package / 'resources')
    elif left != 'nothing':
        (package / 'resources').symlink_to(old if left == 'link' else tmp_path / 'gone')
    reference.make_package(package, pinned)
    assert sorted(p.name for p in package.iterdir()) == ['bin', 'resources'] and not list((package / 'bin').iterdir())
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


def test_an_ignored_file_in_the_checkout_is_refused(source):
    """Orca's .gitignore covers some profiles; one that an earlier release left would be read like the others."""
    folder, _ = source
    (folder / '.gitignore').write_text('**/process_full/\n')
    git(folder, 'add', '.')
    git(folder, 'commit', '-qm', 'ignore')
    commit = git(folder, 'rev-parse', 'HEAD')
    checkout.verify(folder, commit)
    (folder / 'process_full').mkdir()
    (folder / 'process_full/old.json').touch()
    with pytest.raises(SystemExit, match='has changes'):
        checkout.verify(folder, commit)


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
    for path in ('engine/orca/reference.py', 'engine/orca/checkout.py', 'engine/orca/made_from.py', script):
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
    'profiles': 'class Presets:\n    def __init__(self, folder): pass\n    def includes(self, name): return {}\n',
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
    return ["--strict"]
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
    for path in ('engine/orca/reference.py', 'engine/orca/checkout.py', 'engine/orca/made_from.py', 'engine/orca/smoke.py', 'engine/orca/phone-smoke.py', GENERATE,
                 'engine/docker/Dockerfile', 'engine/orca/docker/Dockerfile', 'engine/orca/docker/packages.txt'):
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
    lock = json.loads((ORCA / 'source.json').read_text())
    lock |= {'tag': 'v2.5.5', 'commit': pinned, 'reference': lock['reference'] | {'extracted_sha256': reference.tree(official)}}
    (official.parent / reference.MADE_FROM).write_text(lock['reference']['sha256'])
    (tmp_path / 'engine/orca/source.json').write_text(json.dumps(lock))
    build(tmp_path)
    return tmp_path


def build(workspace):
    made_from.start('engine', 'x86_64', workspace)
    program(workspace / 'build/orca/x86_64/engine/pandy-engine', SLICER)
    made_from.done('engine', 'x86_64', workspace)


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
    'another image': (lambda cube: edit(cube / 'reference/validation.json', image_sha256='0' * 64), 'made in another image'),
    'a record without an image': (without('image_sha256'), 'made in another image'),
    'inputs that are a list': (lambda cube: edit(cube / 'reference/validation.json', input_sha256=['model.3mf']), 'is broken'),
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


@pytest.mark.skipif(os.geteuid() == 0, reason='root may read everything')
@pytest.mark.parametrize('file, message', [('reference/validation.json', 'is broken'), ('reference/out.gcode.3mf', OTHER), ('input/process.json', 'process.json of cube changed')])
def test_an_official_run_that_may_not_be_read_is_refused(workspace, file, message):
    assert smoke(workspace, 'reference').returncode == 0
    (workspace / 'build/orca/smoke/cube' / file).chmod(0)
    run = script(workspace, GENERATE)
    assert run.returncode and message in run.stderr and 'Run smoke.py reference --case cube' in run.stderr


@pytest.mark.skipif(os.geteuid() == 0, reason='root may read everything')
def test_folders_that_may_not_be_read_are_refused(workspace, source, request):
    assert smoke(workspace, 'reference').returncode == 0
    folder = workspace / 'build/orca/smoke/cube/reference'
    folder.chmod(0)
    request.addfinalizer(lambda: folder.chmod(0o755))
    run = script(workspace, GENERATE)
    assert run.returncode and 'has not sliced cube. Run smoke.py reference --case cube' in run.stderr
    (source[0] / '.git/index').write_text('broken')
    with pytest.raises(SystemExit, match="can't be read"):
        checkout.verify(source[0], source[1][1])
    (workspace / ENGINE / 'pandy-engine').chmod(0)
    with pytest.raises(SystemExit, match='not a finished build'):
        made_from.check('engine', 'x86_64', workspace)


def test_an_official_run_with_other_arguments_is_refused(workspace):
    assert smoke(workspace, 'reference').returncode == 0
    stubs = workspace / 'equivalence/pandy_equiv/cases.py'
    stubs.write_text(stubs.read_text().replace('"--strict"', '"--other"'))
    run = smoke(workspace, 'engine')
    assert run.returncode and 'sliced with other arguments. Run smoke.py reference --case cube' in run.stderr


# ---- what smoke.py adds up

@pytest.mark.parametrize('kind, kept', [('nothing', True), ('program', False), ('reference', False), ('image', False), ('input', False), ('broken', False)])
def test_the_summary_only_keeps_what_is_still_about_the_same(workspace, kind, kept):
    assert smoke(workspace, 'reference').returncode == 0 == smoke(workspace, 'engine').returncode
    base = workspace / 'build/orca'
    summary = base / 'engine-smoke.json'
    entry = json.loads(summary.read_text())['cube']
    shutil.copytree(base / 'smoke/cube/input', base / 'smoke/gear/input')  # as if gear had been run before, on its own
    entry |= {f'{kind}_sha256': 'another'} if kind != 'nothing' else {}
    summary.write_text(json.dumps({'gear': entry}) if kind != 'broken' else '{"gear": ')
    assert smoke(workspace, 'engine').returncode == 0
    assert ('gear' in json.loads(summary.read_text())) == kept


# ---- the engine

ENGINE = 'build/orca/x86_64/engine'
OLD_ENGINE = {
    'no record': lambda root: (root / ENGINE / made_from.RECORD).unlink(),
    'a broken record': lambda root: (root / ENGINE / made_from.RECORD).write_text('{'),
    'a build that was broken off': lambda root: edit(root / ENGINE / made_from.RECORD, done=False),
    'another binary': lambda root: program(root / ENGINE / 'pandy-engine', SLICER + '# older'),
    'no binary': lambda root: (root / ENGINE / 'pandy-engine').unlink(),
    'another Dockerfile': lambda root: (root / 'engine/orca/docker/Dockerfile').write_text('FROM another'),
    'another Dockerfile below it': lambda root: (root / 'engine/docker/Dockerfile').write_text('FROM another'),
    'a new source file': lambda root: (root / 'engine/new.c').touch(),
}


@pytest.mark.parametrize('kind', OLD_ENGINE)
def test_an_engine_from_something_else_is_refused(workspace, kind):
    OLD_ENGINE[kind](workspace)
    run = smoke(workspace, 'engine')
    assert run.returncode and 'not a finished build of the pinned Orca' in run.stderr and 'build-engine.sh x86_64' in run.stderr


def test_an_engine_that_changes_while_it_is_copied_is_refused(workspace, monkeypatch):
    first, second = workspace / 'first', workspace / 'second'
    sha = made_from.copy_engine('x86_64', first, second, root=workspace)
    assert sha == reference.digest(first) == reference.digest(second)
    copy = shutil.copy2

    def replaced_after_the_first(source, target):
        copy(source, target)
        source.write_text('another one')
    monkeypatch.setattr(shutil, 'copy2', replaced_after_the_first)
    with pytest.raises(SystemExit, match='changed while it was copied to .*second'):
        made_from.copy_engine('x86_64', first, second, root=workspace)


def test_every_copy_of_the_engine_is_checked():
    """package.py needs a whole build to run, so this looks at how it gets the engine."""
    for name, copies in (('package.py', "copy_engine('aarch64', package / 'bin/pandy-engine', out / 'jniLibs/arm64-v8a/libpandy_orca.so')"),
                         ('smoke.py', "copy_engine(arch, package / 'bin/pandy-engine')")):
        text = (ORCA / name).read_text()
        assert text.count(copies) == 1 and 'copy2(exe' not in text and "copy2(base / arch" not in text


def test_an_engine_of_another_architecture_is_refused(workspace):
    shutil.copytree(workspace / ENGINE, workspace / 'build/orca/aarch64/engine')
    with pytest.raises(SystemExit, match='not a finished build'):
        made_from.check('engine', 'aarch64', workspace)


@pytest.mark.parametrize('swap', [lambda engine: engine.write_text('another one'), lambda engine: os.truncate(engine, 9), Path.unlink], ids=['another', 'half', 'none'])
def test_a_build_does_not_go_on_with_an_engine_that_was_replaced(workspace, swap):
    """The build system would take it for up to date, as it is newer than its sources, and it would get a new record."""
    swap(workspace / ENGINE / 'pandy-engine')
    made_from.start('engine', 'x86_64', workspace)
    assert [p.name for p in (workspace / ENGINE).iterdir()] == [made_from.RECORD]


def test_an_edit_at_the_end_of_a_build_is_noticed(workspace, monkeypatch):
    made_from.start('engine', 'x86_64', workspace)
    program(workspace / ENGINE / 'pandy-engine', SLICER)
    first = made_from.inputs

    def and_edit(*arguments):
        found = first(*arguments)
        (workspace / 'engine/new.c').touch()
        return found
    monkeypatch.setattr(made_from, 'inputs', and_edit)
    made_from.done('engine', 'x86_64', workspace)
    monkeypatch.undo()
    with pytest.raises(SystemExit, match='not a finished build'):
        made_from.check('engine', 'x86_64', workspace)


def test_a_folder_that_is_only_half_emptied_is_not_taken_for_whole(workspace, monkeypatch):
    before = (workspace / 'engine/orca/docker/Dockerfile').read_text()
    (workspace / 'engine/orca/docker/Dockerfile').write_text('FROM another')

    def broken_off(folder):
        raise KeyboardInterrupt
    monkeypatch.setattr(shutil, 'rmtree', broken_off)
    with pytest.raises(KeyboardInterrupt):
        made_from.start('engine', 'x86_64', workspace)
    (workspace / 'engine/orca/docker/Dockerfile').write_text(before)  # back on the branch from before
    with pytest.raises(SystemExit, match='not a finished build'):
        made_from.check('engine', 'x86_64', workspace)


def test_an_engine_of_another_release_is_refused(workspace):
    lock = json.loads((workspace / 'engine/orca/source.json').read_text())
    made_from.check('engine', 'x86_64', workspace)
    (workspace / 'engine/orca/source.json').write_text(json.dumps(lock | {'commit': '0' * 40}))
    with pytest.raises(SystemExit, match='not a finished build'):
        made_from.check('engine', 'x86_64', workspace)


@pytest.mark.parametrize('what', ['deps', 'engine'])
def test_a_build_folder_is_only_built_on_if_it_is_from_the_same(workspace, what):
    folder, maths = workspace / 'build/orca/aarch64' / what, workspace / made_from.MATHS
    program(maths, 'old')
    (workspace / ENGINE / made_from.RECORD).unlink()
    made_from.start(what, 'x86_64', workspace)
    assert maths.exists()  # only the phone builds have it
    made_from.start(what, 'aarch64', workspace)
    assert maths.exists() == (what == 'deps')
    (folder / 'half').touch()
    with pytest.raises(SystemExit, match='not a finished build'):
        made_from.check(what, 'aarch64', workspace)
    made_from.start(what, 'aarch64', workspace)
    assert not (folder / 'half').exists()  # it was broken off, and half a file can look finished
    (folder / 'whole').touch()
    (folder / 'pandy-engine').touch()
    made_from.done(what, 'aarch64', workspace)
    made_from.check(what, 'aarch64', workspace)
    program(maths, 'made with it')
    made_from.start(what, 'aarch64', workspace)
    assert maths.exists() and (folder / 'whole').exists()
    made_from.done(what, 'aarch64', workspace)
    (workspace / 'engine/orca/cc-aarch64').write_text('another compiler')
    with pytest.raises(SystemExit, match='changed during the build'):
        made_from.done(what, 'aarch64', workspace)
    made_from.start(what, 'aarch64', workspace)
    assert [p.name for p in folder.iterdir()] == [made_from.RECORD]


def test_the_libraries_stay_when_only_the_engine_changes(workspace):
    both = [made_from.inputs(what, 'aarch64', workspace) for what in ('deps', 'engine')]
    (workspace / 'engine/orca/headless.c').write_text('changed')
    assert [made_from.inputs(what, 'aarch64', workspace) == before for what, before in zip(('deps', 'engine'), both)] == [True, False]
    (workspace / 'engine/orca/README.md').write_text('changed')
    (workspace / 'engine/orca/smoke.py').write_text('changed')
    assert made_from.inputs('deps', 'aarch64', workspace) == both[0]


@pytest.mark.parametrize('build_script', ['engine/build-engine.sh', 'engine/orca/build-engine.sh'])
def test_glibc_is_unpacked_whole_or_downloaded_again(tmp_path, build_script):
    """The lines of the script itself, with a small archive in place of glibc's."""
    text = (ORCA.parents[1] / build_script).read_text()
    lines = text[text.index('mkdir -p /repo/build/glibc && cd'):text.index('GLIBC_SRC=')].replace('/repo', str(tmp_path))
    glibc = tmp_path / 'build/glibc'
    (glibc / 'glibc-2.39').mkdir(parents=True)
    (glibc / 'glibc-2.39/one').write_text('whole')
    subprocess.run(['tar', 'cJf', 'glibc-2.39.tar.xz', 'glibc-2.39'], cwd=glibc, check=True)
    lines = lines.replace('f77bd47cf8170c57365ae7bf86696c118adb3b120d3259c64c502d3dc1e2d926', reference.digest(glibc / 'glibc-2.39.tar.xz'))
    (glibc / 'glibc-2.39/one').write_text('ha')
    subprocess.run(['bash', '-ec', lines], check=True)
    assert (glibc / 'glibc-2.39/one').read_text() == 'whole'
    os.truncate(glibc / 'glibc-2.39.tar.xz', 9)
    run = subprocess.run(['bash', '-ec', lines], capture_output=True, text=True)
    assert run.returncode and 'Run this again' in run.stderr and not (glibc / 'glibc-2.39.tar.xz').exists()


def test_bambu_studios_phone_engine_is_linked_again_with_another_maths_library(tmp_path):
    """The lines of the script itself, with a maths library that is only a word."""
    text = (ORCA.parent / 'build-engine.sh').read_text()
    start = text.index('    rm -f libpandy-x86libm.a\n')
    before = text[start:text.index('  if [ ! -f \\$B/build.ninja ]')].removesuffix('  fi\n')
    after = next(line for line in text.splitlines() if line.lstrip().startswith('sha256sum') and '> \\$B/x86libm.sha256' in line)
    engine, glibc = tmp_path / 'build/aarch64/engine', tmp_path / 'build/glibc'
    engine.mkdir(parents=True)
    glibc.mkdir()

    def build(word, finish=True):
        """Whether the engine that was there is linked again."""
        program(tmp_path / 'engine/x86-libm/build.sh', f'[ ! -e libpandy-x86libm.a ] && echo {word} > libpandy-x86libm.a')
        lines = f'B=build/aarch64/engine; cd build/glibc\n{before}'.replace('/repo', str(tmp_path)).replace('\\$', '$')
        subprocess.run(['bash', '-ec', lines], cwd=tmp_path, check=True)
        again = not (engine / 'pandy-engine').exists()
        (engine / 'pandy-engine').touch()
        if finish:
            subprocess.run(['bash', '-ec', 'B=build/aarch64/engine; ' + after.replace('\\$', '$')], cwd=tmp_path, check=True)
        return again
    (engine / 'pandy-engine').touch()
    assert build('old')  # nothing says which library it is linked with
    assert not build('old')
    assert build('new')
    (glibc / 'libpandy-x86libm.a').write_text('newer')  # made by Orca's build in the meantime, which has it in the same place
    assert build('newer') and not build('newer')
    assert build('last', finish=False) and build('last')  # broken off while linking
    assert build('another', finish=False) and build('last')  # and then back to the library from before


def test_the_build_scripts_keep_the_records():
    deps, engine, package = ((ORCA / name).read_text() for name in ('build-deps.sh', 'build-engine.sh', 'package.py'))
    order = [text.index(part) for text, parts in ((deps, ('docker/check.sh', 'made_from.py" start deps', 'docker run', 'check-nlopt.sh', 'made_from.py" done deps')),
                                                  (engine, ('docker/check.sh', 'made_from.py" check deps', 'made_from.py" start engine', 'docker run', 'made_from.py" done engine')))
             for part in parts]
    assert order[:5] == sorted(order[:5]) and order[5:] == sorted(order[5:])
    assert package.index("made_from.check('engine', 'aarch64')") < package.index('made_from.copy_engine(')
    # The libraries are recorded as they stay: what is changed in them comes before, and the engine's build only reads them.
    assert deps.index('PacketMath.h') < deps.index('made_from.py" done deps') and deps.index('libavformat.so') < deps.index('made_from.py" done deps')
    assert 'PacketMath.h' not in engine and 'libavformat' not in engine


@pytest.mark.parametrize('on_the_phone, accepted', [('this build', True), ('an older build', False), (None, False)])
def test_phone_smoke_refuses_an_app_that_was_left_on_the_phone(workspace, monkeypatch, on_the_phone, accepted):
    assert smoke(workspace, 'reference').returncode == 0
    apk = app(workspace)
    if on_the_phone:
        (workspace / 'base.apk').write_bytes(apk.read_bytes() if on_the_phone == 'this build' else b'older')
    run = phone_smoke(workspace, monkeypatch)
    assert run.returncode and ('got past the checks' if accepted else "doesn't have the test app that was built here") in run.stderr


def elf(mark):
    """As much of a program as phone-smoke.py looks at."""
    return b'\x7fELF' + b'\x04\0\0\0\x08\0\0\0\x03\0\0\0GNU\0' + mark.ljust(8, b'.')


def app(workspace, engine=elf(b'current'), source=None, resources=True, bambu=elf(b'bambu'), built_here=elf(b'bambu')):
    """The APK built here, and the engines it should hold."""
    built = workspace / 'build/orca/aarch64/engine/pandy-engine'
    made_from.start('engine', 'aarch64', workspace)
    built.write_bytes(elf(b'current') + b'debug symbols')
    made_from.done('engine', 'aarch64', workspace)
    (workspace / 'build/aarch64/engine').mkdir(parents=True)
    (workspace / 'build/aarch64/engine/pandy-engine').write_bytes(built_here + b'debug symbols')
    apk = workspace / 'app/build/outputs/apk/debug/app-debug.apk'
    apk.parent.mkdir(parents=True)
    with zipfile.ZipFile(workspace / 'packed.zip', 'w') as z:
        z.writestr('pandy/source.json', source or (workspace / 'engine/orca/source.json').read_text())
    with zipfile.ZipFile(apk, 'w') as z:
        z.writestr('lib/arm64-v8a/libpandy_orca.so', engine)
        z.writestr('lib/arm64-v8a/libpandy_engine.so', bambu)
        if resources:
            z.write(workspace / 'packed.zip', 'assets/orca-resources.zip')
    return apk


def phone_smoke(workspace, monkeypatch, *arguments):
    """phone-smoke.py with a stand-in for a phone that has base.apk installed and nothing else."""
    program(workspace / 'bin/adb', f"""#!/bin/sh
shift 3
case "$1" in
  pm) [ -e {workspace}/base.apk ] && echo package:{workspace}/base.apk ;;
  sha256sum) sha256sum "$2" ;;
  *) echo got past the checks >&2; exit 1 ;;
esac
""")
    monkeypatch.setenv('PATH', f'{workspace}/bin:{os.environ["PATH"]}')
    return script(workspace, 'engine/orca/phone-smoke.py', '--serial', 'some-phone', *arguments)


@pytest.mark.parametrize('engine, holds, accepted', [
    ('orca', {}, True), ('orca', {'engine': elf(b'older')}, False), ('orca', {'engine': b'no mark'}, False), ('orca', {'source': '{}'}, False),
    ('orca', {'resources': False}, False), ('bambu', {}, True), ('bambu', {'bambu': elf(b'older')}, False),
    ('bambu', {'bambu': b'no mark', 'built_here': b'none either'}, False), ('bambu', {'engine': elf(b'older')}, True)])
def test_phone_smoke_refuses_an_app_with_another_engine(workspace, monkeypatch, engine, holds, accepted):
    assert smoke(workspace, 'reference').returncode == 0
    shutil.copy2(app(workspace, **holds), workspace / 'base.apk')
    run = phone_smoke(workspace, monkeypatch, '--engine', engine)
    assert run.returncode and ('got past the checks' if accepted else f'holds another {engine} engine') in run.stderr


def test_phone_smoke_refuses_an_engine_from_something_else(workspace, monkeypatch):
    assert smoke(workspace, 'reference').returncode == 0
    shutil.copy2(app(workspace), workspace / 'base.apk')
    (workspace / 'engine/new.c').touch()
    run = phone_smoke(workspace, monkeypatch)
    assert run.returncode and 'not a finished build of the pinned Orca' in run.stderr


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


@pytest.mark.parametrize('spoil', [lambda job: (job / 'model.3mf').write_text('broken'), shutil.rmtree, lambda job: job.chmod(0), lambda job: job.chmod(0o444)],
                         ids=['a broken model', 'no inputs', 'a folder that may not be listed', 'a folder that may only be listed'])
def test_inputs_that_cannot_be_read_are_refused(workspace, spoil, request):
    if 'may' in request.node.name and os.geteuid() == 0:
        pytest.skip('root may read everything')
    assert smoke(workspace, 'reference').returncode == 0
    job = workspace / 'build/orca/smoke/cube/input'
    request.addfinalizer(lambda: job.is_dir() and job.chmod(0o755))
    spoil(job)
    for run in (script(workspace, GENERATE), script(workspace, 'engine/orca/phone-smoke.py', '--serial', 'none')):
        assert run.returncode and 'model.3mf' in run.stderr and 'changed since the official run' in run.stderr


@pytest.mark.parametrize('packed', [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA], ids=['stored', 'deflate', 'bzip2', 'lzma'])
def test_a_3mf_that_is_damaged_anywhere_counts_as_unreadable(tmp_path, packed):
    """Every byte in turn: what comes out is the same as before, or nothing, and never an error."""
    file = tmp_path / 'out.gcode.3mf'
    with zipfile.ZipFile(file, 'w', packed) as z:
        z.writestr(zipfile.ZipInfo('Metadata/ä.gcode'), 'G1 X1\n' * 20, packed)
    whole, before = file.read_bytes(), reference.contents(file)
    assert len(before) == 1
    refused = 0
    for n in range(len(whole)):
        for value in (0, 255, whole[n] ^ 1):
            file.write_bytes(whole[:n] + bytes([value]) + whole[n + 1:])
            found = reference.contents(file)
            assert not found or list(found.values()) == list(before.values())
            refused += not found
    assert refused > len(whole) / 2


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

DOCKERFILE, PACKAGES = (ORCA / 'docker/Dockerfile').read_text(), (ORCA / 'docker/packages.txt').read_text()
BASE = (ORCA.parent / 'docker/Dockerfile').read_text()


@pytest.fixture
def image(tmp_path):
    """Both check.sh next to their Dockerfiles, with a stand-in for Docker that has an image built from [built_from] on one from [base]."""
    for name in ('orca/docker', 'docker'):
        shutil.copytree(ORCA.parent / name, tmp_path / 'engine' / name)

    def check(built_from, *arguments, sudo='shift 5; exec "$@"', packages=PACKAGES, base=BASE, script='orca/docker/check.sh'):
        for name, text in (('orca', built_from), ('studio', base)):
            (tmp_path / f'pandy-{name}-Dockerfile').unlink(missing_ok=True)
            if text is not None:
                (tmp_path / f'pandy-{name}-Dockerfile').write_text(text)
        # In place of the image's own files: only the path of the copies differs.
        path = tmp_path / 'engine' / script
        path.write_text(path.read_text().replace('< /etc/pandy-', f'< {tmp_path}/pandy-'))
        (tmp_path / 'installed').write_text(''.join(line if line.startswith('deinstall') else f'installed {line}' for line in packages.splitlines(True)))
        program(tmp_path / 'bin/dpkg-query', f'#!/bin/sh\nexec /bin/cat {tmp_path}/installed\n')
        program(tmp_path / 'bin/sudo', f'#!/bin/sh\n{sudo}\n')
        return subprocess.run([path, *arguments], capture_output=True, text=True,
                              env={**os.environ, 'PATH': f'{tmp_path}/bin:{os.environ["PATH"]}'})
    return check


@pytest.mark.parametrize('arguments', [['some-image'], []], ids=['from outside', 'from inside'])
@pytest.mark.parametrize('base', ['another', None])
def test_an_image_on_top_of_another_one_is_refused(image, arguments, base):
    run = image(DOCKERFILE, *arguments, base=base and BASE.replace('gcc-13 ', 'gcc-12 '))
    assert run.returncode and "wasn't built from the current engine/docker/Dockerfile" in run.stderr


@pytest.mark.parametrize('base, accepted', [('the same', True), ('another', False), (None, False)])
def test_bambu_studios_image_is_checked_too(image, base, accepted):
    run = image(None, 'some-image', base={'the same': BASE, 'another': BASE + '\n', None: None}[base], script='docker/check.sh')
    assert (run.returncode == 0) == accepted, run.stderr
    assert accepted or "wasn't built from the current engine/docker/Dockerfile" in run.stderr
    run = image(None, 'some-image', script='docker/check.sh', sudo='echo no docker here >&2; exit 1')
    assert run.returncode and 'no docker here' in run.stderr and 'Build it' not in run.stderr


@pytest.mark.parametrize('path, arguments', [('engine/build-deps.sh', ['x86_64']), ('engine/build-engine.sh', ['aarch64']), ('engine/tests/eigen-parity.sh', []),
                                             ('engine/x86-conversions/test.sh', []), ('engine/tools/try-x86.sh', ['.'])])
def test_every_script_that_uses_bambu_studios_image_checks_it(tmp_path, path, arguments):
    for name in (path, 'engine/docker/check.sh', 'engine/docker/Dockerfile'):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ORCA.parents[1] / name, tmp_path / name)
    program(tmp_path / 'build/glibc/libpandy-x86libm.a', '')
    program(tmp_path / 'bin/sudo', f'#!/bin/sh\necho "$@" >> {tmp_path}/ran\necho unknown\n')
    program(tmp_path / 'bin/qemu', '')
    run = subprocess.run(['bash', tmp_path / path, *arguments], capture_output=True, text=True,
                         env={**os.environ, 'PATH': f'{tmp_path}/bin:{os.environ["PATH"]}', 'PANDY_QEMU': f'{tmp_path}/bin/qemu', 'STUDIO_IMAGE': 'my-image'})
    assert run.returncode and "The image my-image wasn't built from the current engine/docker/Dockerfile" in run.stderr
    assert len((tmp_path / 'ran').read_text().splitlines()) == 1  # the look into the image, and nothing after it


def test_no_other_script_uses_bambu_studios_image():
    engine = ORCA.parent
    users = {p.relative_to(engine).as_posix() for p in engine.rglob('*.sh') if re.search(r'STUDIO_IMAGE|docker run[^#]*pandy-studio-build', p.read_text())}
    assert users == {'build-deps.sh', 'build-engine.sh', 'tests/eigen-parity.sh', 'x86-conversions/test.sh', 'tools/try-x86.sh'}


def test_both_images_keep_their_dockerfile():
    for text, name in ((BASE, 'studio'), (DOCKERFILE, 'orca')):
        assert f'COPY Dockerfile /etc/pandy-{name}-Dockerfile\n' in text and f'grep -qx "ARG SNAPSHOT=$SNAPSHOT" /etc/pandy-{name}-Dockerfile' in text


@pytest.mark.parametrize('arguments', [['some-image'], []], ids=['from outside', 'from inside'])
@pytest.mark.parametrize('built_from, accepted', [
    (DOCKERFILE, True),
    (DOCKERFILE.replace('clang-18=1:18.1.3-1ubuntu1', 'clang-18=1:18.1.8-1'), False),  # the same day, another package
    (None, False)], ids=['the same', 'another package version', 'unknown'])
def test_an_image_from_another_dockerfile_is_refused(image, arguments, built_from, accepted):
    run = image(built_from, *arguments)
    assert (run.returncode == 0) == accepted, run.stderr
    assert accepted or "wasn't built from the current" in run.stderr


@pytest.mark.parametrize('arguments', [['some-image'], []], ids=['from outside', 'from inside'])
@pytest.mark.parametrize('packages, accepted', [
    (lambda have: have + 'qemu-user-static 1:8.2.2+ds-0ubuntu1.18\n', True),  # the image with the emulator
    (lambda have: have.replace('clang-18 1:18.1.3-1ubuntu1\n', 'clang-18 1:18.1.8-1\n'), False),  # changed by hand
    (lambda have: have.replace('cmake 3.', 'cmake 2.'), False),  # an older image below it
    (lambda have: have.replace('clang-18 1:18.1.3-1ubuntu1\n', ''), False),
    (lambda have: have.replace('clang-18 1:18.1.3-1ubuntu1\n', 'deinstall clang-18 1:18.1.3-1ubuntu1\n'), False)], ids=['one more', 'another version', 'an older base', 'one less', 'one removed'])
def test_an_image_with_other_packages_is_refused(image, arguments, packages, accepted):
    assert packages(PACKAGES) != PACKAGES
    run = image(DOCKERFILE, *arguments, packages=packages(PACKAGES))
    assert (run.returncode == 0) == accepted, run.stderr
    assert accepted or "doesn't have these packages" in run.stderr


@pytest.mark.parametrize('end', ['', '\n', '\n\n', '\n# \n\n'])
def test_how_the_dockerfile_ends_does_not_matter(image, tmp_path, end):
    text = DOCKERFILE.rstrip('\n') + end
    (tmp_path / 'engine/orca/docker/Dockerfile').write_text(text)
    for arguments in (['some-image'], []):
        run = image(text, *arguments)
        assert run.returncode == 0, run.stderr
        assert image(text + '\n', *arguments).returncode


def test_an_empty_list_of_packages_lets_nothing_through(image, tmp_path):
    (tmp_path / 'engine/orca/docker/packages.txt').write_text('')  # as after a list that couldn't be made
    run = image(DOCKERFILE, 'some-image')
    assert run.returncode and 'packages.txt is empty' in run.stderr


def test_the_list_of_packages_needs_an_image(image):
    assert image(DOCKERFILE, '--packages', 'some-image').stdout == PACKAGES
    run = image(DOCKERFILE, '--packages')
    assert run.returncode == 2 and 'Usage: check.sh --packages IMAGE' in run.stderr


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


def test_the_eigen_test_refuses_libraries_from_something_else(workspace):
    (workspace / 'engine/orca/tests').mkdir()
    eigen = Path(shutil.copy2(ORCA / 'tests/eigen-parity.sh', workspace / 'engine/orca/tests'))
    for arch in ('x86_64', 'aarch64'):
        run = subprocess.run(['bash', eigen], capture_output=True, text=True)
        assert run.returncode and f'{arch}/deps is not a finished build' in run.stderr
        made_from.start('deps', arch, workspace)
        made_from.done('deps', arch, workspace)
    assert not (workspace / 'build/orca/probe').exists()
