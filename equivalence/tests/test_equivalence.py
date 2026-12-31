import hashlib
import json
import os
import math
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import matrix
import run
import geometry
import yellow_diagnostics
from pandy_equiv import cases, models, profiles, runners, safety, verify_settings


class FakePresets:
    def resolve(self, name):
        return {
            'M': {'printer_model': 'X1', 'machine_start_gcode': 'G28\nG29'},
            'P': {'layer_height': '0.2', 'wall_loops': '2', 'outer_wall_speed': ['200'],
                  'sparse_infill_density': '15%', 'post_process': ['danger']},
            'F': {'filament_density': ['1.26'], 'filament_max_volumetric_speed': ['21'], 'filament_id': 'PLA'},
        }[name].copy()


def example():
    return {'printer': 'M', 'process': 'P', 'filaments': ['F'], 'objects': cases.plate('cube'),
            'process_overrides': {'wall_loops': '3'}, 'filament_overrides': {}, 'args': [], 'note': 'fixture'}


# The plates of both suites in release 0.1.12, for test_the_suites_keep_the_plates_they_had_in_0_1_12.
SMOKE_0_1_12 = """
09b8c99b 123a1714 174066a5 21fdefd2 2842aca4 2f5fbbf4 34e5ef17 37aa67d3 38ed368e 3e501e1f 3e5b7e62 4999c639
535e3f1f 61da84a2 62417d62 650948c4 6a4cf934 6c491a9d 71fa7bb7 7610890f 77aed493 89b5e7f4 93c241e7 a4a31c49
bf2c350b c3aedb21 ccce4b31 d7084067 dc1595ca f9a60639 fb34ece0
"""
SMOKE_STABLE_0_1_12 = """
08a68d97 109bdf8b 150a22b7 174066a5 18290c1b 1a25dea2 1da5d706 2960f4dd 2bd6c1f3 31bbaf81 3739d98c 395262a5
450858fd 47f036f7 4b0c3a66 645bc470 6e58c15b 78fb19af 80693e93 82cf4890 84b81cc3 87fd9ce1 90512367 9621c6c6
9a05250c 9a1baf10 a199d348 a7628a81 d2212759 e06d4029 f1e2eda4
"""


class EquivalenceTests(unittest.TestCase):
    def test_loop_completion_diagnostic_preserves_material_difference(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / 'phone.3mf', Path(tmp) / 'reference.3mf'
            header = 'G90\nM83\n; CHANGE_LAYER\n; FEATURE: Floating vertical shell\n'
            with zipfile.ZipFile(a, 'w') as z:
                z.writestr('Metadata/plate_1.gcode', header +
                           'G1 X0 Y0\nG1 X1 E.1\nG1 Y1 E.1\nG1 X0 E.1\nG1 Y.06 E.1\n')
            with zipfile.ZipFile(b, 'w') as z:
                z.writestr('Metadata/plate_1.gcode', header +
                           'G1 X1 Y1\nG1 X0 E.2\nG1 Y0 E.2\nG1 X1 E.2\nG1 Y.94 E.2\n')
            result = yellow_diagnostics.measure(a, b, 0, 'Floating vertical shell', .06)
            self.assertGreater(result['raw_distance_mm'], .02)
            self.assertAlmostEqual(0., result['completed_distance_mm_diagnostic_only'])
            self.assertEqual(-50., result['filament_change_percent'])
            self.assertEqual(0., result['bounds_delta_mm'])
            self.assertEqual(1, len(result['closed_gaps_mm']['phone']))
            self.assertEqual(1, len(result['closed_gaps_mm']['reference']))

    def test_geometry_ignores_unretraction_but_keeps_full_circle_arcs(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'plate.3mf'
            with zipfile.ZipFile(p, 'w') as z:
                z.writestr('Metadata/plate_1.gcode', '\n'.join([
                    'M83', '; CHANGE_LAYER', '; FEATURE: Outer wall',
                    'G1 X10 Y10', 'G1 E.8', 'G1 X11 E.1', 'G2 I-1 J0 E.1',
                ]))
            paths = geometry.parse(p)[0]['walls']
            self.assertAlmostEqual(0.2, paths[1])
            self.assertGreater(len(paths[0]), 20)
            self.assertEqual(1, sum((pt == (10, 10)).all() for pt in paths[0]))

    def test_smoke_stable_is_smoke_without_what_varies(self):
        with patch.object(cases, 'resolved_profiles', return_value={}):
            smoke, stable, varying = cases.smoke(), cases.smoke_stable(), [c['id'] for c in cases.varying()]
        plain, seeded = [c for c in smoke if not c.get('seeds') and c['id'] not in varying], [c for c in smoke if c.get('seeds')]
        self.assertEqual((['all'], [[1, 2, 3]]), ([c['process_overrides'].get('fuzzy_skin') for c in seeded], [c['seeds'] for c in seeded]))
        self.assertEqual(seeded, stable[len(plain):], 'the detection is off there already')
        self.assertEqual('0', seeded[0]['process_overrides']['detect_floating_vertical_shell'])
        self.assertEqual([], [c for c in smoke if 'fuzzy_skin' in c['process_overrides'] and not c.get('seeds')])
        for before, after in zip(plain, stable):
            self.assertEqual({**before['process_overrides'], 'detect_floating_vertical_shell': '0'}, after['process_overrides'])
            for key in ('printer', 'process', 'filaments', 'objects', 'filament_overrides', 'args'):
                self.assertEqual(before[key], after[key], key)
        for suite in (plain + stable, smoke):
            self.assertEqual(len(suite), len({c['id'] for c in suite}))

    def test_materialise_resolves_and_applies_overrides(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cases, 'preset_library', return_value=FakePresets()):
            c = example(); c['id'] = cases.case_id(c)
            p = Path(tmp); cases.materialise(c, p)
            machine = json.loads((p / 'machine.json').read_text())
            process = json.loads((p / 'process.json').read_text())
            filament = json.loads((p / 'filament1.json').read_text())
            self.assertEqual(machine['printer_model'], 'X1')
            self.assertEqual(process['outer_wall_speed'], ['200'])
            self.assertEqual(process['wall_loops'], '3')
            self.assertNotIn('post_process', process)
            self.assertEqual(filament['filament_max_volumetric_speed'], ['21'])
            self.assertEqual(filament['filament_id'], 'PLA')
            self.assertEqual(process['inherits'], 'P')
            fixture = json.loads((Path(__file__).resolve().parents[2] / 'shared/src/androidUnitTest/resources/resolved-job-parity.json').read_text())
            self.assertEqual(fixture, {'machine.json': machine, 'process.json': process, 'filament1.json': filament})
            changed = example(); changed['process_overrides'] = {'wall_loops': '4'}
            self.assertNotEqual(c['id'], cases.case_id(changed))
            with self.assertRaises(ValueError):
                cases.materialise({**c, 'process_overrides': {'post_process': 'bad'}}, p)

    def test_materialise_gives_each_filament_its_own_overrides_like_the_app(self):
        own = [{'nozzle_temperature': ['231']}, {}]
        with tempfile.TemporaryDirectory() as tmp, patch.object(cases, 'preset_library', return_value=FakePresets()), \
                patch.dict(cases.PRINTERS, {'M': ('M', 'P', 'F')}):
            cases.materialise(cases.make('M', filaments=['F', 'F'], filament_overrides=own), Path(tmp))
            temperatures = [json.loads((Path(tmp) / f'filament{i}.json').read_text()).get('nozzle_temperature') for i in (1, 2)]
            self.assertEqual(['231'], temperatures[0])
            self.assertNotEqual(['231'], temperatures[1])
            for bad in ([{}], [{}, {'post_process': 'x'}]):
                with self.assertRaises(ValueError):
                    cases.materialise(cases.make('M', filaments=['F', 'F'], filament_overrides=bad), Path(tmp))

    def test_materialise_passes_nozzle_volume_types_like_the_app(self):
        # The same command line as SliceJob.arguments() (NozzleVolumeTypeTest in the app): the option before --slice.
        with tempfile.TemporaryDirectory() as tmp, patch.object(cases, 'preset_library', return_value=FakePresets()), \
                patch.dict(cases.PRINTERS, {'M': ('M', 'P', 'F')}):
            plain = cases.make('M')
            self.assertEqual(['--load-settings', 'machine.json;process.json', '--load-filaments', 'filament1.json',
                              '--arrange', '0', '--slice', '0', '--export-3mf', 'out.gcode.3mf', 'model.3mf'], cases.materialise(plain, Path(tmp) / 'a'))
            flow = cases.make('M', nozzle_volume_type=['High Flow', 'Standard'])
            self.assertEqual(['--load-settings', 'machine.json;process.json', '--load-filaments', 'filament1.json',
                              '--nozzle-volume-type', 'High Flow,Standard', '--arrange', '0', '--slice', '0', '--export-3mf', 'out.gcode.3mf', 'model.3mf'],
                             cases.materialise(flow, Path(tmp) / 'b'))
            self.assertNotEqual(plain['id'], flow['id'])
            self.assertNotIn('nozzle_volume_type', (Path(tmp) / 'b' / 'machine.json').read_text())

    def test_materialise_gives_objects_their_filament_colours_and_nozzles_like_the_app(self):
        # The same command line as SliceJob.arguments() (SeveralFilamentsTest in the app).
        with tempfile.TemporaryDirectory() as tmp, patch.object(cases, 'preset_library', return_value=FakePresets()), \
                patch.dict(cases.PRINTERS, {'M': ('M', 'P', 'F')}):
            plain = cases.make('M', cases.plate('cube', 'cylinder'), filaments=['F', 'F'])
            cases.materialise(plain, Path(tmp) / 'a')
            both = cases.make('M', cases.printed_with(cases.plate('cube', 'cylinder'), 1, 2), filaments=['F', 'F'], colours=['#FFFFFF', '#212121'], filament_map=[2, 1])
            self.assertEqual(['--load-settings', 'machine.json;process.json', '--load-filaments', 'filament1.json;filament2.json',
                              '--filament-colour', '#FFFFFF;#212121', '--filament-map-mode', 'Manual', '--filament-map', '2,1',
                              '--arrange', '0', '--slice', '0', '--export-3mf', 'out.gcode.3mf', 'model.3mf'], cases.materialise(both, Path(tmp) / 'b'))
            self.assertNotEqual(plain['id'], both['id'])
            with zipfile.ZipFile(Path(tmp) / 'a' / 'model.3mf') as z:
                self.assertNotIn('Metadata/model_settings.config', z.namelist())
            with zipfile.ZipFile(Path(tmp) / 'b' / 'model.3mf') as z:
                settings = z.read('Metadata/model_settings.config').decode()
            self.assertIn('<object id="1"><metadata key="extruder" value="1"/></object><object id="2"><metadata key="extruder" value="2"/></object>', settings)

    def test_every_coloured_smoke_plate_uses_all_its_filaments(self):
        with patch.object(cases, 'resolved_profiles', return_value={}):
            coloured = [c for c in cases.smoke() if '--filament-colour' in c['args']]
        self.assertEqual(6, len(coloured))
        for c in coloured:
            self.assertGreater(len(c['filaments']), 1, c['note'])
            self.assertEqual(set(range(1, len(c['filaments']) + 1)), {o['filament'] for o in c['objects']}, c['note'])

    def test_the_suites_keep_the_plates_they_had_in_0_1_12(self):
        """Each plate is still compared as strictly as in that release. A plate's id also covers the model generator's code, so this
        takes everything else in the case. The X2D that prints two filaments is the only plate of smoke missing from smoke-stable."""
        def plates(suite):
            return {hashlib.sha256(json.dumps({k: v for k, v in c.items() if k != 'id'}, sort_keys=True).encode()).hexdigest()[:8] for c in suite}
        with patch.object(cases, 'resolved_profiles', return_value={}):
            smoke, stable, varying = cases.smoke(), cases.smoke_stable(), cases.varying()
        self.assertEqual(set(), set(SMOKE_0_1_12.split()) - plates(smoke))
        self.assertEqual(set(), set(SMOKE_STABLE_0_1_12.split()) - plates(stable))
        self.assertEqual(['X2D, a filament for each object'], [c['note'] for c in varying])
        self.assertEqual(sorted(c['note'] for c in smoke if not c.get('seeds')),
                         sorted([c['note'].removesuffix(', floating shells off') for c in stable if not c.get('seeds')] + [c['note'] for c in varying]))

    def test_the_plate_is_sliced_as_placed_like_the_app(self):
        # PlacementTest in the app expects the same numbers.
        square = lambda x, y: ['0x0', f'{x}x0', f'{x}x{y}', f'0x{y}']
        dual = ['0x0,325x0,325x320,0x320', '25x0,350x0,350x320,25x320']
        for machine, tower in ((dict(printable_area=square(256, 256)), (15, 220)), (dict(printable_area=square(180, 180)), (15, 144)),
                               (dict(printable_area=square(330, 320)), (15, 284)),
                               (dict(printable_area=square(350, 320), extruder_printable_area=dual), (40, 284)),
                               (dict(printable_area=square(256, 256), extruder_printable_area=['20.5x0,256x0,256x256,20.5x256']), (36, 220))):
            self.assertEqual(['--arrange', '0', f'--wipe-tower-x={tower[0]}', f'--wipe-tower-y={tower[1]}'], cases.placement_arguments(machine))
        self.assertEqual(['--arrange', '0', '--wipe-tower-x=15', '--wipe-tower-y=212'],
                         cases.placement_arguments(dict(printable_area=square(256, 256)), cases.FOUR_FILAMENTS_ROOM))
        for unreadable in ({}, dict(printable_area=[]), dict(printable_area=['0x0', '256x0']), dict(printable_area=['0x0', 'a', '256x256'])):
            self.assertEqual(['--arrange', '0'], cases.placement_arguments(unreadable))
        self.assertIn('--wipe-tower-x=15', cases.placement_arguments(dict(printable_area=square(256, 256), extruder_printable_area=['', '0x0'])))

    def test_layouts_are_printable_without_rearranging(self):
        def boxes(plate):
            for o in plate:
                v = models.MODELS[o['model']]().v
                w, h = (max(p[i] for p in v) - min(p[i] for p in v) for i in (0, 1))
                yield o['x'] - w / 2, o['y'] - h / 2, o['x'] + w / 2, o['y'] + h / 2

        by_object = {'print_sequence': 'by object'}
        for names, overrides, bed, gap in ((cases.FEATURES, {}, 180, 10), (cases.FEATURES, by_object, 256, 70),
                                           (('cube', 'cylinder', 'sphere', 'torus', 'gear'), {}, 256, 10),
                                           (('overhangs', 'torus'), {}, 180, 10)):
            found = list(boxes(cases.plate(*names, overrides=overrides)))
            for i, a in enumerate(found):
                self.assertTrue(all(abs(v - 128) < bed / 2 for v in a), names)
                for b in found[:i]:
                    self.assertGreaterEqual(max(a[0] - b[2], b[0] - a[2], a[1] - b[3], b[1] - a[3]), gap, names)

    def test_random_plates_fit_the_printer(self):
        class Beds(FakePresets):
            def resolve(self, name):
                size = {'Small': 180, 'Large': 256}.get(name)
                return {**super().resolve('M' if size else name), **({'printable_area': ['0x0', f'{size}x0', f'{size}x{size}', f'0x{size}']} if size else {})}
        profiles = {'process': {'P': {'print_sequence': 'by layer'}}, 'filament': {'F': {}}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(cases, 'preset_library', return_value=Beds()), \
                patch.object(cases, 'PROFILES', Path(tmp) / 'profiles.json'), \
                patch.dict(cases.PRINTERS, {k: (k, 'P', 'F') for k in ('Small', 'Large')}), \
                patch.object(cases, '_values', return_value=['by object']):
            cases.PROFILES.write_text(json.dumps(profiles))
            for printer, bed in (('Small', 180), ('Large', 256)):
                made = cases.random_cases(1, 200, printer)
                self.assertTrue(all(c['process_overrides'] == {'print_sequence': 'by object'} for c in made))
                self.assertTrue(all(cases.fits(c['objects'], (0, 0, bed, bed)) for c in made))
                self.assertEqual({1, 2, 3}, {len(c['objects']) for c in made}, 'Plates that fit keep all their objects')
        wide = cases.plate('overhangs', 'cube', overrides={'print_sequence': 'by object'})
        self.assertFalse(cases.fits(wide, (0, 0, 180, 180)))
        self.assertTrue(cases.fits(wide, (0, 0, 256, 256)))

    def test_by_object_plates_hold_at_most_four_objects(self):
        by_object = {'print_sequence': 'by object'}
        self.assertEqual(4, len(cases.plate(*['cube'] * 4, overrides=by_object)))
        with self.assertRaises(ValueError):
            cases.plate(*['cube'] * 5, overrides=by_object)

    def test_objects_stand_in_the_middle_of_the_printers_plate(self):
        class Small(FakePresets):
            def resolve(self, name):
                return {**super().resolve(name), **({'printable_area': ['0x0', '180x0', '180x180', '0x180']} if name == 'M' else {})}
        with tempfile.TemporaryDirectory() as tmp, patch.object(cases, 'preset_library', return_value=Small()):
            p = Path(tmp); cases.materialise(example(), p)
            with zipfile.ZipFile(p / 'model.3mf') as z:
                item = z.read('3D/3dmodel.model').decode().split('<item ')[1]
            size = max(v[0] for v in models.MODELS['cube']().v)
            self.assertIn(f'{90 - size / 2:.6f} {90 - size / 2:.6f} 0.000000"', item)

    def test_success_must_contain_effective_settings(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cases, 'preset_library', return_value=FakePresets()):
            p = Path(tmp); c = example(); c['id'] = cases.case_id(c); cases.materialise(c, p)
            output = p / 'output.3mf'
            def write(values):
                with zipfile.ZipFile(output, 'w') as z:
                    z.writestr('Metadata/plate_1.gcode', 'G28\nG29\n')
                    z.writestr('Metadata/project_settings.config', json.dumps(values))
            good = {'printer_model': 'X1', 'layer_height': '0.2', 'wall_loops': '3', 'outer_wall_speed': ['200'],
                    'sparse_infill_density': '15%', 'filament_density': ['1.26'], 'filament_max_volumetric_speed': ['21']}
            write(good); self.assertEqual([], verify_settings.verify(output, p, c))
            write({**good, 'outer_wall_speed': ['60'], 'filament_max_volumetric_speed': ['2']})
            errors = verify_settings.verify(output, p, c)
            self.assertTrue(any('outer_wall_speed' in e for e in errors))
            self.assertTrue(any('filament_max_volumetric_speed' in e for e in errors))
            write({k: v for k, v in good.items() if k != 'wall_loops'})
            self.assertTrue(any('wall_loops' in e for e in verify_settings.verify(output, p, c)))

    def test_each_filaments_nozzle_variants_are_checked_at_their_own_position(self):
        names = ['Direct Drive Standard', 'Direct Drive High Flow']
        filament = {'filament_extruder_variant': names, 'filament_max_volumetric_speed': ['25', '40']}
        key = 'filament_max_volumetric_speed'
        actual = {'filament_self_index': ['1', '1', '2', '2'], 'filament_extruder_variant': names * 2, key: ['21', '29', '25', '40']}
        self.assertEqual([('25', 2), ('40', 3)], verify_settings._filament_values(actual, filament, key, 1))
        # End to end: any wrong value of either filament still fails, whichever nozzle variant it belongs to.
        c = {'filaments': ['a', 'b'], 'process_overrides': {}, 'filament_overrides': {}}
        process = {'layer_height': '0.2', 'wall_loops': '3', 'sparse_infill_density': '15%', 'outer_wall_speed': '200'}
        first = {**filament, key: ['21', '29'], 'filament_density': ['1.26', '1.26']}
        second = {**filament, 'filament_density': ['1.28', '1.28']}
        good = {**actual, **process, 'printer_model': 'X1', 'filament_density': ['1.26', '1.26', '1.28', '1.28']}
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            for name, value in (('machine', {'printer_model': 'X1'}), ('process', process), ('filament1', first), ('filament2', second)):
                (p / f'{name}.json').write_text(json.dumps(value))
            def errors(values):
                with zipfile.ZipFile(p / 'out.3mf', 'w') as z:
                    z.writestr('Metadata/plate_1.gcode', 'G28\n')
                    z.writestr('Metadata/project_settings.config', json.dumps({**good, key: values}))
                return verify_settings.verify(p / 'out.3mf', p, c)
            self.assertEqual([], errors(['21', '29', '25', '40']))
            for n in range(4):
                wrong = ['21', '29', '25', '40']; wrong[n] = '2'
                self.assertEqual(1, len(errors(wrong)), n)
            self.assertTrue(errors(['25', '40', '21', '29']))  # the two filaments swapped
            self.assertTrue(errors(['21', '29']))  # filament 2 missing
            # Overrides of each filament's own, one value per nozzle variant, are found at the same places.
            c['filament_overrides'] = [{key: first[key]}, {key: second[key]}]
            self.assertEqual([], errors(['21', '29', '25', '40']))
            self.assertEqual(1, len(errors(['21', '29', '25', '2'])))
            # One value of each filament's own, where the sliced file lists every nozzle variant.
            c['filament_overrides'] = [{key: ['23']}, {key: ['27']}]
            for name, value in (('filament1', {**first, key: ['23']}), ('filament2', {**second, key: ['27']})):
                (p / f'{name}.json').write_text(json.dumps(value))
            self.assertEqual([], errors(['23', '23', '27', '27']))
            for wrong in (['23', '23', '23', '27'], ['23', '23', '27', '23'], ['23', '27', '27', '27']):
                self.assertEqual(1, len(errors(wrong)), wrong)
            for name, value in (('filament1', first), ('filament2', second)):
                (p / f'{name}.json').write_text(json.dumps(value))
            c['filament_overrides'] = {}
            # Filament 2's High Flow row missing from every list: consistent with itself, but not what was asked for.
            good.update(filament_self_index=['1', '1', '2'], filament_extruder_variant=[*names, names[0]])
            self.assertTrue(errors(['21', '29', '25']))
            # Lists that don't name exactly the variants asked for, though every first value is right.
            right = ['21', '29', '25', '40']
            for owners, variants, values in ((['1', '1', '2', '2'], [names[0]] * 2 + names, right),       # doubled
                                             (['1', '1', '2', '2'], [names[0], 'Other', *names], right),  # unknown
                                             (['1', '1', '2'], names * 2, right),                         # lengths differ
                                             ([], [], ['21', '25'])):                                     # no lists
                good.update(filament_self_index=owners, filament_extruder_variant=variants)
                self.assertTrue(any(e.startswith(key + ': ') for e in errors(values)), (owners, variants))
        # One value per filament: compared at the filament's own index.
        single = {'filament_extruder_variant': names, key: ['25']}
        self.assertEqual([(['25'], 1)], verify_settings._filament_values({key: ['21', '25']}, single, key, 1))

    def test_a_stable_case_only_passes_on_the_first_output(self):
        with patch.object(cases, 'resolved_profiles', return_value={}), patch.object(run, 'STABLE', None), \
                tempfile.TemporaryDirectory() as tmp:
            stable, other = cases.smoke_stable()[0], cases.smoke()[0]
            for case, status, want in ((stable, 'pass', 'pass'), (stable, 'pass-matches-reference-variant', 'FAIL'),
                                       (stable, 'pass-both-refused', 'FAIL'), (stable, 'FAIL', 'FAIL'),
                                       (other, 'pass-matches-reference-variant', 'pass-matches-reference-variant'),
                                       (other, 'pass-both-refused', 'pass-both-refused')):
                output = Path(tmp) / 'candidate' / case['id']; output.mkdir(parents=True, exist_ok=True)
                with patch.object(run, 'judge', return_value={'id': case['id'], 'status': status}):
                    self.assertEqual(want, run.check_case(case, None, None, Path(tmp))['status'], (case['note'], status))
                self.assertEqual(want == 'FAIL', output.exists())  # a failing output is kept

    def seeded(self, tmp, ours=None, theirs=None, trace=None, code=lambda who, seed: 0):
        """Judges a case with two seeds. [ours], [theirs]: seed -> the outer wall each side draws, by default the seed's own."""
        case = {'id': 'x', 'note': 'n', 'seeds': [1, 2], 'filaments': ['f'], 'process_overrides': {}, 'filament_overrides': {}}
        asked = []

        class Side:
            def __init__(self, name, walls):
                self.name, self.walls = name, walls or (lambda seed: f'G1 X{seed} E1')

            def describe(self):
                return {'image_id': 'i'}

            def run(self, inputs, args, out_dir, seed=None):
                asked.append((self.name, seed))
                out_dir.mkdir(parents=True)
                if wall := self.walls(seed):
                    with zipfile.ZipFile(out_dir / 'out.gcode.3mf', 'w') as z:
                        z.writestr('Metadata/plate_1.gcode', f'G28\nG29\n; CHANGE_LAYER\n; FEATURE: Outer wall\n{wall}\n; FEATURE: Sparse infill\nG1 X9 E1\n')
                        z.writestr('Metadata/project_settings.config', '{}')
                    (out_dir / 'result.json').write_text('{"return_code": 0}')
                used = trace(self.name, seed) if trace else f'seed {seed}\n'
                if used is not None:
                    (out_dir / 'random.txt').write_text(used)
                return runners.Run(code(self.name, seed), 1.0, '', '', out_dir)

        with tempfile.TemporaryDirectory(dir=tmp) as folder, patch.object(run, 'BUILD', Path(folder)), patch.object(run, 'STABLE', {'x'}), \
                patch.object(cases, 'materialise', return_value=['--slice']), patch.object(verify_settings, 'verify', side_effect=lambda *_: []):
            row = run.check_case(case, Side('official', theirs), Side('engine', ours), Path(folder) / 'run')
        self.assertEqual({('official', 1), ('official', 2), ('engine', 1), ('engine', 2)}, set(asked))
        return row

    def test_a_case_with_random_numbers_passes_on_the_same_bytes_for_each_seed(self):
        with tempfile.TemporaryDirectory() as tmp:
            row = self.seeded(tmp)
            self.assertEqual(('pass', 2), (row['status'], len(row['compare']['gcode'])))
            self.assertEqual('FAIL', self.seeded(tmp, ours=lambda s: f'G1 X{s if s == 1 else 7} E1')['status'], 'other bytes with the second seed')
            self.assertEqual('FAIL', self.seeded(tmp, ours=lambda s: s == 1 and 'G1 X1 E1')['status'], 'no slice with the second seed')

    def test_random_numbers_have_to_arrive(self):
        with tempfile.TemporaryDirectory() as tmp:
            still = self.seeded(tmp, ours=lambda s: 'G1 X5 E1', theirs=lambda s: 'G1 X5 E1')
            self.assertEqual('FAIL', still['status'], 'the same bytes, but the seeds move nothing')
            for name in ('official', 'engine'):
                for used in (None, '', 'seed 7\n', 'seed 1\nseed 1\n'):
                    row = self.seeded(tmp, trace=lambda who, seed: used if who == name and seed == 1 else f'seed {seed}\n')
                    side = row['reference' if name == 'official' else 'candidate']
                    self.assertEqual(('FAIL', 1), (row['status'], len(side['profile_errors'])), (name, used))

    def test_a_run_that_ends_with_an_error_is_no_slice(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, side in (('official', 'reference'), ('engine', 'candidate')):
                for seed in (1, 2):
                    row = self.seeded(tmp, code=lambda who, s: 137 if (who, s) == (name, seed) else 0)
                    self.assertEqual(('FAIL', ['output exists, but the slicer ended with 137']), (row['status'], row[side]['profile_errors']), (name, seed))

    def test_the_exit_code_counts_without_seeds_too(self):
        case = {'id': 'x', 'note': 'n', 'filaments': ['f'], 'process_overrides': {}, 'filament_overrides': {}}

        def judged(theirs, ours):
            """[theirs], [ours]: the exit code, the return code in result.json, and whether there is a G-code file."""
            def side(code, said, sliced):
                def go(inputs, args, out_dir, seed=None):
                    out_dir.mkdir(parents=True)
                    if sliced:
                        with zipfile.ZipFile(out_dir / 'out.gcode.3mf', 'w') as z:
                            z.writestr('Metadata/plate_1.gcode', 'G1 X1 E1')
                            z.writestr('Metadata/project_settings.config', '{}')
                    (out_dir / 'result.json').write_text(json.dumps({'return_code': said}))
                    return runners.Run(code, 1.0, '', '', out_dir)
                return Mock(run=go, describe=lambda: {'image_id': 'i'})
            with tempfile.TemporaryDirectory() as folder, patch.object(run, 'BUILD', Path(folder)), patch.object(cases, 'materialise', return_value=[]), \
                    patch.object(verify_settings, 'verify', side_effect=lambda *_: []):
                return run.judge(case, side(*theirs), side(*ours), Path(folder) / 'run')['status']
        good, refused = (0, 0, True), (238, -18, False)
        self.assertEqual(['pass', 'pass-both-refused'], [judged(good, good), judged(refused, refused)])
        for bad in ((1, 0, True), (139, 0, True), (-1, 0, True)):
            self.assertEqual(['FAIL', 'FAIL'], [judged(good, bad), judged(bad, good)], bad)
        for bad in ((0, -18, False), (137, -18, False), (238, 0, False)):
            self.assertEqual(['FAIL', 'FAIL'], [judged(refused, bad), judged(bad, refused)], bad)

    def test_other_users_can_read_the_random_programs(self):
        with tempfile.TemporaryDirectory() as tmp:
            def compiled(*_, **__):
                next(Path(tmp).rglob('random-*')).joinpath('complete').touch()
                return subprocess.CompletedProcess([], 0)
            before = os.umask(0o077)
            try:
                with patch.object(runners, 'REPO', Path(tmp)), patch.object(runners.subprocess, 'run', side_effect=compiled):
                    self.assertEqual(0o755, runners.random_tools().stat().st_mode & 0o777)
            finally:
                os.umask(before)

    def test_official_slices_with_other_random_programs_dont_count(self):
        with patch.object(cases, 'resolved_profiles', return_value={}):
            plain, seeded = cases.make('X1 Carbon'), cases.make('X1 Carbon', seeds=[1])
            with patch.object(cases, 'random_identity', return_value='changed'):
                self.assertEqual(plain['id'], cases.make('X1 Carbon')['id'])
                self.assertNotEqual(seeded['id'], cases.make('X1 Carbon', seeds=[1])['id'])

    def test_a_suite_has_every_case_once(self):
        with patch.object(cases, 'resolved_profiles', return_value={}):
            both = next(c['id'] for c in cases.smoke_stable() if c['note'].startswith('X1 Carbon'))
            self.assertEqual(2, len(run.named(f'case:{both}')))  # smoke-stable's, and the sweep's of the same setting
            self.assertEqual([both], [c['id'] for c in run.suite(f'case:{both}')])
            for name in ('smoke', 'smoke-stable', 'sweep'):
                ids = [c['id'] for c in run.suite(name)]
                self.assertEqual(len(ids), len(set(ids)))
                self.assertEqual(list(dict.fromkeys(c['id'] for c in run.named(name))), ids)

    def test_a_doubled_case_stays_where_it_came_first(self):
        a, b, again, c = ({'id': i, 'note': n} for i, n in (('a', 'first'), ('b', ''), ('a', 'second'), ('c', '')))
        with patch.object(run, 'named', return_value=[a, b, again, c]):
            kept = run.suite('any')
        self.assertEqual(['a', 'b', 'c'], [k['id'] for k in kept])
        self.assertIs(a, kept[0])

    def test_unknown_failure_and_bad_settings_cannot_pass_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp); ref = p / 'ref'; candidate = p / 'phone'; ref.mkdir(); candidate.mkdir()
            for d in (ref, candidate):
                (d / 'run.json').write_text(json.dumps({'sliced': False, 'cli_return_code': None, 'profile_errors': []}))
            self.assertEqual('red', matrix.classify([ref], candidate)[0])
            for d in (ref, candidate):
                (d / 'run.json').write_text(json.dumps({'sliced': True, 'cli_return_code': 0, 'profile_errors': ['bad flow']}))
            self.assertEqual('red', matrix.classify([ref], candidate)[0])

    def test_geometry_similarity_is_not_called_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp); ref = p / 'ref'; ref2 = p / 'ref2'; candidate = p / 'phone'; ref.mkdir(); ref2.mkdir(); candidate.mkdir()
            for d, text in ((ref, 'G28\nG29\n; CHANGE_LAYER\n; Z_HEIGHT: 0.2\n'), (ref2, 'G28\nG29\n; CHANGE_LAYER\n; Z_HEIGHT: 0.2\n; official variant\n'), (candidate, 'G28\nG29\n; CHANGE_LAYER\n; Z_HEIGHT: 0.2\n; different\n')):
                (d / 'run.json').write_text(json.dumps({'sliced': True, 'cli_return_code': 0, 'profile_errors': []}))
                with zipfile.ZipFile(d / 'out.gcode.3mf', 'w') as z:
                    z.writestr('Metadata/plate_1.gcode', text)
                    z.writestr('Metadata/project_settings.config', '{"wall_loops":"2"}')
            self.assertEqual('unverified', matrix.classify([ref], candidate)[0])
            with patch.object(matrix, 'paths', return_value={}), patch.object(matrix, 'diffs', return_value={}):
                status, detail = matrix.classify([ref, ref2], candidate)
            self.assertEqual('variant', status)
            self.assertTrue(detail['within_official_variation'])
            # Support-only changes remain light green even when the official runs also vary.
            import numpy as np
            support = {1: {'Support': (np.array([[0., 0.], [1., 1.]]), 1.)}}
            with patch.object(matrix, 'paths', return_value=support), patch.object(matrix, 'diffs', side_effect=[
                {(1, 'Support'): .5}, {(1, 'Support'): .5}, {(1, 'Support'): .5},
            ]):
                self.assertEqual('blue', matrix.classify([ref, ref2], candidate)[0])
            # A difference on layer 1 cannot excuse an unrelated error on layer 2.
            with patch.object(matrix, 'paths', return_value={}), patch.object(matrix, 'diffs', side_effect=[
                {(1, 'Outer wall'): 10.0}, {(2, 'Outer wall'): 1.0}, {(2, 'Outer wall'): 1.0},
            ]):
                self.assertEqual('red', matrix.classify([ref, ref2], candidate)[0])
            with patch.object(matrix, 'paths', return_value={}), patch.object(matrix, 'geometry_grade', return_value='variant'), patch.object(matrix, 'diffs', side_effect=[
                {(1, 'Outer wall'): math.inf}, {(1, 'Outer wall'): 1.0}, {(1, 'Outer wall'): 1.0},
            ]):
                self.assertEqual('unverified', matrix.classify([ref, ref2], candidate)[0])
            with patch.object(matrix, 'paths', return_value={}), patch.object(matrix, 'geometry_grade', return_value='red'), patch.object(matrix, 'diffs', side_effect=[
                {(1, 'Outer wall'): math.inf}, {(1, 'Outer wall'): 1.0}, {(1, 'Outer wall'): 1.0},
            ]):
                self.assertEqual('red', matrix.classify([ref, ref2], candidate)[0])
            with zipfile.ZipFile(candidate / 'out.gcode.3mf', 'w') as z:
                z.writestr('Metadata/plate_1.gcode', 'G28\nG29\n; CHANGE_LAYER\n; Z_HEIGHT: 0.2\n')
                z.writestr('Metadata/project_settings.config', '{"wall_loops":"3"}')
            status, detail = matrix.classify([ref, ref2], candidate)
            self.assertEqual('red', status)
            self.assertTrue(detail.get('effective_settings_differ'))

    def test_tiers_separate_support_seams_infill_and_significant_changes(self):
        import numpy as np
        points = np.array([[0., 0.], [1., 1.]])
        def paths(feature, p=points, amount=1.): return {1: {feature: (p, amount)}}
        self.assertEqual('blue', matrix.geometry_grade({(1, 'Support'): 4.}, paths('Outer wall'), paths('Outer wall'), {}))
        self.assertEqual('yellow', matrix.geometry_grade({(1, 'Sparse infill'): .2}, paths('Sparse infill'), paths('Sparse infill'), {}))
        self.assertEqual('yellow', matrix.geometry_grade({(1, 'Outer wall'): .015}, paths('Outer wall'), paths('Outer wall'), {}))
        self.assertEqual('yellow', matrix.geometry_grade({(1, 'Gap infill'): .0015}, paths('Gap infill'), paths('Gap infill'), {}))
        self.assertEqual('red', matrix.geometry_grade({(1, 'Gap infill'): .03}, paths('Gap infill'), paths('Gap infill'), {}))
        self.assertEqual('red', matrix.geometry_grade({(1, 'Inner wall'): .05}, paths('Inner wall'), paths('Inner wall'), {}))
        self.assertEqual('red', matrix.geometry_grade({(1, 'Support'): math.inf}, paths('Outer wall'), paths('Support'), {}))
        bigger = points * 1.1
        self.assertEqual('red', matrix.geometry_grade({(1, 'Outer wall'): .1}, paths('Outer wall', bigger), paths('Outer wall'), {}))
        self.assertEqual('red', matrix.geometry_grade({(1, 'Sparse infill'): .2}, paths('Sparse infill', amount=.5), paths('Sparse infill'), {}))
        self.assertEqual('red', matrix.geometry_grade({(1, 'Sparse infill'): .5}, paths('Sparse infill'), paths('Sparse infill'), {}))

    def test_candidate_safety_checks_start_and_temperatures(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'slice.3mf'
            def make(g):
                with zipfile.ZipFile(p, 'w') as z: z.writestr('Metadata/plate_1.gcode', g)
            make('G28\nG29\nM104 S220\n; CHANGE_LAYER\n'); self.assertEqual([], safety.problems(p))
            make('G28\nG29\n; CHANGE_LAYER\nM104 S999\n'); self.assertTrue(safety.problems(p))
            make('G28\nG29\n; CHANGE_LAYER\nM104S999\n'); self.assertTrue(safety.problems(p))
            make('G28\nG29\n; CHANGE_LAYER\nM190 R150\n'); self.assertTrue(safety.problems(p))
            make('G28\n; CHANGE_LAYER\nG29\n'); self.assertTrue(safety.problems(p))
            make('G28\nM1002 judge_flag auto_bed_leveling_flag\n; CHANGE_LAYER\n'); self.assertTrue(safety.problems(p))
            make('G29\nG28\n; CHANGE_LAYER\n'); self.assertTrue(safety.problems(p))
            make('G28\nG29\n'); self.assertTrue(safety.problems(p))

    def test_unsafe_identical_output_is_red(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp); ref = p / 'ref'; candidate = p / 'candidate'; ref.mkdir(); candidate.mkdir()
            for d in (ref, candidate):
                (d / 'run.json').write_text(json.dumps({'sliced': True, 'cli_return_code': 0, 'profile_errors': []}))
                with zipfile.ZipFile(d / 'out.gcode.3mf', 'w') as z:
                    z.writestr('Metadata/plate_1.gcode', 'G28\nG29\n; CHANGE_LAYER\nM104S999\n')
                    z.writestr('Metadata/project_settings.config', '{}')
            self.assertEqual('red', matrix.classify([ref], candidate)[0])

    def test_layer_heights_detect_dimension_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref, candidate = Path(tmp) / 'ref', Path(tmp) / 'candidate'
            ref.mkdir(); candidate.mkdir()
            for d, z in ((ref, '.2'), (candidate, '.3')):
                (d / 'run.json').write_text(json.dumps({'sliced': True, 'cli_return_code': 0, 'profile_errors': []}))
                with zipfile.ZipFile(d / 'out.gcode.3mf', 'w') as output:
                    output.writestr('Metadata/plate_1.gcode', f'G28\nG29\n; CHANGE_LAYER\n; Z_HEIGHT: 0{z}\n')
                    output.writestr('Metadata/project_settings.config', '{}')
            self.assertEqual('red', matrix.classify([ref, ref], candidate)[0])

    def test_identical_paths_with_wrong_material_are_not_equivalent(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref, candidate = Path(tmp) / 'ref', Path(tmp) / 'candidate'; ref.mkdir(); candidate.mkdir()
            for d, e in ((ref, 1), (candidate, 2)):
                (d / 'run.json').write_text(json.dumps({'sliced': True, 'cli_return_code': 0, 'profile_errors': []}))
                with zipfile.ZipFile(d / 'out.gcode.3mf', 'w') as z:
                    z.writestr('Metadata/plate_1.gcode', f'G28\nG29\nM83\n; CHANGE_LAYER\n; Z_HEIGHT: 0.2\n; FEATURE: Outer wall\nG1 X1 E{e}\n')
                    z.writestr('Metadata/project_settings.config', '{}')
            status, detail = matrix.classify([ref, ref], candidate)
            self.assertEqual('red', status)
            self.assertIn('Outer wall', detail['features'])

    def test_stale_matrix_results_are_not_current(self):
        item = ('cube', 'baseline', {}); ident = {'engine_sha256': 'e', 'resources_sha256': 'r'}
        valid = {'input_format': cases.INPUT_FORMAT, 'classification_version': matrix.CLASSIFICATION_VERSION,
                 'validation_sha256': matrix.validation_hash(), 'case': 'new', 'engine': 'e', 'resources': 'r', 'reference_image': 'image',
                 'phone_model': 'test phone', 'phone_abi': 'arm64', 'phone_sdk': '28', 'phone_cpu': 0}
        with patch.object(matrix, 'cell_case', return_value={'id': 'new'}):
            self.assertTrue(matrix.current_result(valid, item, ident, 'image'))
            self.assertTrue(matrix.current_inputs(valid | {'classification_version': -1, 'validation_sha256': 'old'}, item, ident, 'image'))
            for changed in ({'input_format': 2}, {'validation_sha256': 'old'}, {'case': 'old'}, {'engine': 'old'}, {'resources': 'old'}, {'reference_image': 'old'}):
                self.assertFalse(matrix.current_result(valid | changed, item, ident, 'image'))

    def test_solid_column_uses_a_valid_100_percent_pattern(self):
        kw = next(kw for label, _, kw in matrix.columns() if label == 'solid rectilinear')
        self.assertEqual('100%', kw['overrides']['sparse_infill_density'])
        pattern = kw['overrides']['sparse_infill_pattern']
        self.assertIn(pattern, cases.SCHEMA['sparse_infill_pattern']['enum'])
        self.assertIn(pattern, cases.SCHEMA['top_surface_pattern']['enum'])

    def test_seam_changes_require_matching_completed_contours_and_dimensions(self):
        from pandy_equiv.toolpaths import Primitive, PathGeometry
        def ring(radius, shift=0, gap=.06):
            start = shift + gap / (2 * radius)
            sweep = math.tau - gap / radius
            xy = lambda t: (radius * math.cos(t), radius * math.sin(t))
            return {0: {'Outer wall': (PathGeometry([Primitive(xy(start), xy(start+sweep), (0., 0.), sweep)]), 1.)}}
        a, b = ring(6.), ring(6., .1)
        changes = {(0, 'Outer wall'): .03}
        self.assertTrue(matrix.seam_differences(changes, a, b, .06))
        self.assertFalse(matrix.seam_differences(changes, a, ring(6.02, .1), .06))
        self.assertFalse(matrix.seam_differences(changes, a, ring(6., .1, gap=.1), .06))

    def test_missing_qemu_fails_before_preparing_or_mounting_inputs(self):
        runner = runners.Engine(Path('/missing/package'), 'aarch64')
        with patch('pathlib.Path.is_file', return_value=False), patch.object(runners, '_prepare') as prepare:
            with self.assertRaisesRegex(RuntimeError, 'QEMU is unavailable'):
                runner.run(Path('/input'), [], Path('/output'))
            prepare.assert_not_called()

    def test_pandy_qemu_names_the_emulator_on_this_machine(self):
        with tempfile.TemporaryDirectory() as tmp:
            qemu, work = Path(tmp).resolve() / 'my-qemu', Path(tmp) / 'work'
            runner = runners.Engine(Path('/package'), 'aarch64')
            with patch.dict('os.environ', {'PANDY_QEMU': str(qemu)}), patch.object(runners, '_prepare', return_value=work) as prepare, \
                    patch.object(runners, '_finish'), patch.object(runners.subprocess, 'run') as run:
                with self.assertRaisesRegex(RuntimeError, 'my-qemu'):
                    runner.run(Path('/input'), [], Path('/output'))
                prepare.assert_not_called()
                qemu.write_text('')
                runner.run(Path('/input'), ['--slice'], Path('/output'))
            command = run.call_args[0][0]
            self.assertIn(f'{qemu}:/usr/bin/qemu-aarch64-static:ro', command)  # another file here, the same path inside
            self.assertEqual(['/usr/bin/qemu-aarch64-static', '/pkg/bin/pandy-engine', '--slice'], command[command.index(runners.BUILD_IMAGE) + 1:][:3])
        with patch.dict('os.environ'):
            runners.os.environ.pop('PANDY_QEMU', None)
            self.assertEqual('/usr/bin/qemu-aarch64-static', runners.host_qemu())

    def test_desktop_full_resources_are_verified_without_accepting_changed_files(self):
        from types import SimpleNamespace
        full = {'resources_sha256': 'full', 'resources_files': 2}
        runner = runners.Engine(Path('/package'), 'x86_64')
        with patch.object(runners.subprocess, 'run', return_value=SimpleNamespace(stdout='full 2 subset 1')), \
             patch.object(runners, 'resources_identity', return_value=full), \
             patch.object(runners, 'package_identity', return_value=full) as identity:
            self.assertEqual(full, runners.verify_resources(runners.Reference(), runner)['reference'])
            identity.return_value = {'resources_sha256': 'changed', 'resources_files': 2}
            with self.assertRaisesRegex(RuntimeError, 'resources differ'):
                runners.verify_resources(runners.Reference(), runner)

    def test_cached_reclassification_revalidates_effective_settings_and_input_identity(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cases, 'preset_library', return_value=FakePresets()):
            c = example(); c['id'] = cases.case_id(c)
            root = Path(tmp); base = root / 'cells' / c['id']; inputs = base / 'inputs'
            cases.materialise(c, inputs)
            for d in (base / 'ref-reference-0', base / 'phone'):
                d.mkdir()
                (d / 'run.json').write_text(json.dumps({'sliced': True, 'returncode': 0, 'cli_return_code': 0, 'profile_errors': []}))
                (d / 'result.json').write_text('{"return_code":0}')
                with zipfile.ZipFile(d / 'out.gcode.3mf', 'w') as z:
                    z.writestr('Metadata/plate_1.gcode', 'G28\nG29\n; CHANGE_LAYER\n; Z_HEIGHT: 0.2\n')
                    z.writestr('Metadata/project_settings.config', '{}')
            record = {'case': c['id'], 'reference_runs': 1}
            _, result = matrix._reclassify_saved_cell(('example', record, 'reference', str(root)))
            self.assertEqual('red', result['status'])
            self.assertTrue(result['detail']['invalid_effective_settings'])
            bad = c | {'process_overrides': {'wall_loops': '4'}}
            (inputs / 'case.json').write_text(json.dumps(bad))
            with self.assertRaisesRegex(ValueError, 'cached input identity'):
                matrix._reclassify_saved_cell(('example', record, 'reference', str(root)))

    def test_profile_cycles_and_missing_ancestors_are_rejected(self):
        lib = profiles.Presets.__new__(profiles.Presets)
        lib.by_name = {'a': {'inherits': 'b'}, 'b': {'inherits': 'a'}}
        with self.assertRaises(ValueError): lib.resolve('a')
        with self.assertRaises(ValueError): lib.includes('a')
        lib.by_name = {'a': {'inherits': 'missing'}}
        with self.assertRaises(KeyError): lib.resolve('a')

    def test_benchy_stl_integrity_and_import(self):
        data = b' ' * 80 + struct.pack('<I', 1) + struct.pack('<12fH', 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'benchy.stl'; path.write_bytes(data)
            with patch.object(models, 'BENCHY_PATH', path), patch.object(models, 'BENCHY_SHA256', hashlib.sha256(data).hexdigest()):
                mesh = models.benchy(); self.assertEqual(3, len(mesh.v)); self.assertEqual([(0, 1, 2)], mesh.t)
                path.write_bytes(data + b'x')
                with self.assertRaises(ValueError): models.benchy()

    @unittest.skipUnless(models.BENCHY_PATH.is_file(), 'requires the pinned reference resources')
    def test_benchy_model_xml_matches_editor_output(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cases, 'preset_library', return_value=FakePresets()):
            p = Path(tmp); c = example(); c['objects'] = cases.plate('benchy'); c['id'] = cases.case_id(c)
            cases.materialise(c, p)
            with zipfile.ZipFile(p / 'model.3mf') as z:
                digest = hashlib.sha256(z.read('3D/3dmodel.model')).hexdigest()
            self.assertEqual('ad0ebfc5be3c7da9ab50176c14f3fbda1eda8fc7114dc977f3e46387072d0b98', digest)


if __name__ == '__main__':
    unittest.main()
