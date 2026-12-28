"""What an earlier release or a broken-off run left in the workspace must not be used for the pinned release."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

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


@pytest.mark.parametrize('found, accepted', [('the same', True), ('20250101T000000Z', False), ('', False)])
def test_an_image_with_other_packages_is_refused(tmp_path, found, accepted):
    wanted = next(line.split('=')[1] for line in (ORCA / 'docker/Dockerfile').read_text().splitlines() if line.startswith('ARG SNAPSHOT='))
    sudo = tmp_path / 'sudo'  # instead of asking Docker
    sudo.write_text(f'#!/bin/sh\necho "{wanted if found == "the same" else found}"\n')
    sudo.chmod(0o755)
    run = subprocess.run([ORCA / 'docker/check.sh', 'some-image'], env={**os.environ, 'PATH': f'{tmp_path}:{os.environ["PATH"]}'}, capture_output=True, text=True)
    assert (run.returncode == 0) == accepted
