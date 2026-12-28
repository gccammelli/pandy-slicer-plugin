#!/usr/bin/env python3
"""Regenerates orca-job-parity.json: the pinned Orca's own presets, and the inputs its official build accepted with
--strict. Run after `engine/orca/smoke.py reference --case cube`, which writes and slices those inputs.

    python3 shared/src/androidUnitTest/resources/generate-orca-parity.py
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / 'engine/orca'))
import checkout
from reference import input_problems

PRESETS = ('filament1.json', 'process.json', 'machine.json')
lock = json.loads((ROOT / 'engine/orca/source.json').read_text())
checkout.verify()  # the fixture names the pinned commit
resources = ROOT / 'third_party/orcaslicer/resources'
cube = ROOT / 'build/orca/smoke/cube'
inputs = cube / 'input'
run = json.loads((cube / 'reference/validation.json').read_text())
if not run['ok'] or run.get('orca_versions') != [lock['tag'].removeprefix('v')]:
    raise SystemExit(f'The official Orca {lock["tag"]} did not accept the cube job; run smoke.py reference --case cube.')
changed = input_problems(run['input_sha256'], inputs, (*PRESETS, 'case.json'))
if changed:
    raise SystemExit(f'{", ".join(changed)} changed since the official run; run smoke.py reference --case cube.')
case = json.loads((inputs / 'case.json').read_text())
index = json.loads((resources / 'profiles/BBL.json').read_text())


def chain(group, name):
    """The preset's index entry with everything it inherits or includes, parents first."""
    entry = next(e for e in index[group] if e['name'] == name)
    preset = json.loads((resources / 'profiles/BBL' / entry['sub_path']).read_text())
    parents = [preset['inherits']] if preset.get('inherits') else []
    needed = [e for parent in [*preset.get('include', []), *parents] for e in chain(group, parent)]
    return [*needed, entry]


groups = {}
for group, names in (('machine_list', [case['printer']]), ('process_list', [case['process']]), ('filament_list', case['filaments'])):
    entries = [e for name in names for e in chain(group, name)]
    groups[group] = [dict(e) for n, e in enumerate(entries) if e not in entries[:n]]
profiles = {'profiles/BBL.json': json.dumps(groups)}
for entries in groups.values():
    for entry in entries:
        path = 'profiles/BBL/' + entry['sub_path']
        profiles[path] = (resources / path).read_text()
expected = {}
for name in PRESETS:
    expected[name] = json.loads((inputs / name).read_text())
    if expected[name]['version'] != lock['tag'].removeprefix('v'):
        raise SystemExit(f'{name} was prepared for Orca {expected[name]["version"]}, not {lock["tag"]}.')
fixture = {'source': f'OrcaSlicer {lock["tag"]}, {lock["commit"]} ({lock["license"]})', 'profiles': profiles, 'expected': expected}
(HERE / 'orca-job-parity.json').write_text(json.dumps(fixture, indent=1) + '\n')
print(HERE / 'orca-job-parity.json')
