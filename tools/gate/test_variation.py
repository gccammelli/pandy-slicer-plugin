"""The comparison for plates that vary by design: another random wall passes, anything else has to be found."""
import json
import math
import random
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import variation  # noqa: E402

SETTINGS = {"seam_gap": "15%", "nozzle_diameter": ["0.4"], "resolution": "0.012", "fuzzy_skin_thickness": "0.3",
            "fuzzy_skin_point_distance": "0.8", "fuzzy_skin": "all", "sparse_infill_density": "15%"}
LAYERS, PER_MM = 4, 0.0307


def ring(radius):
    return [(128 + radius * math.cos(2 * math.pi * i / 64), 128 + radius * math.sin(2 * math.pi * i / 64)) for i in range(64)]


def moved(points, dice, thickness=0.3, distance=0.8):
    """Upstream's fuzzy_polyline() on a closed line."""
    out, before, left = [], points[-1], dice.random() * distance * 3 / 8
    for p in points:
        size, at = math.dist(before, p), left
        while at < size:
            r, dx, dy = (2 * dice.random() - 1) * thickness, (p[0] - before[0]) / size, (p[1] - before[1]) / size
            out.append((before[0] + dx * at - dy * r, before[1] + dy * at + dx * r))
            at += distance * 3 / 4 + dice.random() * distance / 2
        left, before = at - size, p
    return out


def closed(points, start=0, gap=0.06):
    """A closed line from its start to a gap before it."""
    line = [*points[start:], *points[:start], points[start]]
    while math.dist(line[-1], line[-2]) <= gap:
        gap -= math.dist(line[-1], line[-2]); line.pop()
    (ax, ay), (bx, by) = line[-2:]
    share = 1 - gap / math.dist(line[-1], line[-2])
    return [*line[:-1], (ax + (bx - ax) * share, ay + (by - ay) * share)]


def printed(line, per_mm=PER_MM):
    text = [f"G1 X{line[0][0]:.3f} Y{line[0][1]:.3f} F60000"]
    return text + [f"G1 X{b[0]:.3f} Y{b[1]:.3f} E{math.dist(a, b) * per_mm:.5f}" for a, b in zip(line, line[1:])]


def plate(seed=None, thickness=0.3):
    """The parts of a plate with two walls, an inner wall and infill; without a [seed] its walls are smooth."""
    dice = random.Random(seed)
    parts = [("start", ["M73 P0 R10", "M104 S220", "G28", "G29"])]
    for n in range(1, LAYERS + 1):
        parts.append((f"layer {n}", ["; CHANGE_LAYER", f"; Z_HEIGHT: {n * 0.2:.1f}", "; LAYER_HEIGHT: 0.2", f"G1 Z{n * 0.2 + 0.4:.1f} F60000", f"G1 Z{n * 0.2:.1f} F600", "M991 S0", "M73 P5 R9"]))
        for name, radius in (("outside", 20), ("hole", 11)):
            points = ring(radius)
            points = moved(points, dice, thickness) if seed is not None and n > 1 else points
            parts.append((f"{name} {n}", ["; FEATURE: Outer wall", f"G1 F{dice.randint(3000, 9000)}", *printed(closed(points, dice.randrange(len(points)) if seed else 0))]))
        parts.append((f"inner {n}", ["; FEATURE: Inner wall", *printed(closed(ring(19.5), dice.randrange(64) if seed else 0), 0.0332)]))
        parts.append((f"infill {n}", ["; FEATURE: Sparse infill", *(l for k in range(-3, 4) for l in printed([(115 + n, 128.0 + k), (140 + n, 128.0 + k)]))]))
    return parts + [("end", ["; FEATURE: Custom", "M104 S0", "M140 S0"])]


class VariationTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.smooth = self.slice(plate(), fuzzy_skin="none")
        self.officials = [self.slice(plate(seed)) for seed in range(1, 6)]

    def slice(self, parts, **settings):
        path = self.root / "plate.3mf"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(variation.SETTINGS, json.dumps({**SETTINGS, **settings}))
            z.writestr("Metadata/plate_1.gcode", "\n".join(l for _, lines in parts for l in lines) + "\n")
        return variation.Slice(path)

    def found(self, parts, **settings):
        return variation.fuzzy_walls(self.officials, self.smooth, self.slice(parts, **settings))

    def changed(self, name, change, seed=50):
        """A plate with one of its parts changed."""
        parts = [(n, change(list(lines)) if n == name else lines) for n, lines in plate(seed)]
        self.assertNotEqual(plate(seed), parts)
        return self.found(parts)

    def test_another_random_wall_passes_with_every_official_slice(self):
        for seed in range(20, 40):
            ours = self.slice(plate(seed))
            for official in self.officials:
                self.assertEqual([], variation.differences(official, self.smooth, ours), seed)

    def test_filament(self):
        def more(factor, only=None):
            def change(lines):
                at = [i for i, l in enumerate(lines) if " E" in l]
                for i in at if only is None else [max(at, key=lambda i: float(lines[i].split("E")[1]))]:
                    move, e = lines[i].split("E")
                    lines[i] = f"{move}E{float(e) * factor:.5f}"
                return lines
            return change
        self.assertIn("filament of layer 3's Outer wall", self.changed("outside 3", more(1.05, only="one piece")))
        for factor in (1.02, 0.98):
            self.assertIn("filament of layer 3's Outer wall", self.changed("outside 3", more(factor)))
            self.assertIn("Inner wall of layer 3", self.changed("inner 3", more(factor)))
        self.assertIn("Sparse infill of layer 3", self.changed("infill 3", more(1.001)))

    def test_walls(self):
        gone = [p for p in plate(50) if p[0] != "hole 3"]
        self.assertIn("walls of layer 3: 1 walls, not 2 walls", self.found(gone))
        twice = [q for p in plate(50) for q in ([p, p] if p[0] == "outside 3" else [p])]
        self.assertIn("walls of layer 3: no simple lines, not 2 walls", self.found(twice))
        extra = [q for p in plate(50) for q in ([p, ("", ["; FEATURE: Outer wall", *printed(closed(ring(15)))])] if p[0] == "outside 3" else [p])]
        self.assertIn("walls of layer 3: 3 walls, not 2 walls", self.found(extra))
        other = {n: lines for n, lines in plate(51)}
        again = [(n, other[n] if n == "hole 3" else lines) for n, lines in plate(50)]
        self.assertEqual([], self.found(again), "a random wall from another slice")
        swapped = [q for p in again for q in ([p, ("", other["outside 3"])] if p[0] == "outside 3" else [] if p[0] == "hole 3" else [p])]
        self.assertIn("walls of layer 3: 2 walls where one belongs", self.found(swapped), "one wall twice, moved otherwise, and the other left out")

    def test_places(self):
        def aside(by):
            return lambda lines: [" ".join(f"X{float(w[1:]) + by:.3f}" if w[0] == "X" else w for w in l.split()) if l.startswith("G1 X") else l for l in lines]
        self.assertIn("walls of layer 3: 0 walls where one belongs", self.changed("outside 3", aside(1)))
        self.assertIn("Sparse infill of layer 3", self.changed("infill 3", aside(0.01)))
        self.assertIn("Inner wall of layer 3", self.changed("inner 3", aside(0.05)))
        self.assertEqual([], self.changed("inner 3", aside(0.001)), "the rounding of G-code")

    def test_a_line_printed_at_the_height_of_a_lift(self):
        def lifted(lines):
            at = max(i for i, l in enumerate(lines) if " E" in l)  # its last line: up before it, down again after it
            return [*lines[:at], "G1 Z1 F60000", lines[at], "G1 Z0.6 F60000", *lines[at + 1:]]
        for part, feature in (("infill 3", "Sparse infill"), ("outside 3", "walls"), ("inner 3", "Inner wall")):
            self.assertEqual([f"height of layer 3's {feature}"], self.changed(part, lifted))
        self.assertEqual([], self.changed("infill 3", lambda l: [*l, "G1 Z1 F60000", "G1 X10 Y10", "G1 Z0.6 F60000"]), "a lift without printing")

    def test_fuzzy_skin_off_or_thicker(self):
        wrong = "a wall is fuzzy and shouldn't be, or the other way round"
        self.assertIn(f"walls of layer 2: {wrong}", self.found(plate()))
        smooth = dict(plate())
        self.assertEqual([f"walls of layer 3: {wrong}"], self.found([(n, smooth[n] if n == "hole 3" else lines) for n, lines in plate(50)]))
        self.assertIn(f"walls of layer 1: {wrong}", self.found([(n, dict(plate(51))["outside 2"] if n == "outside 1" else lines) for n, lines in plate(50)]))
        self.assertIn("walls of layer 2: 0 walls where one belongs", self.found(plate(50, thickness=0.6)))

    def test_everything_else_has_to_be_the_same(self):
        self.assertIn("start", self.changed("start", lambda l: ["M104 S225" if x == "M104 S220" else x for x in l]))
        self.assertIn("end", self.changed("end", lambda l: l[:-1]))
        self.assertIn("commands of layer 3", self.changed("layer 3", lambda l: [*l, "M104 S230"]))
        self.assertIn("commands of layer 3", self.changed("infill 3", lambda l: [*l, "T1"]))
        self.assertIn("layers", self.changed("layer 3", lambda l: [x.replace("LAYER_HEIGHT: 0.2", "LAYER_HEIGHT: 0.3") for x in l]))
        self.assertIn("heights of layer 3", self.changed("layer 3", lambda l: [x.replace("G1 Z0.6", "G1 Z0.7") for x in l]))
        self.assertIn("Sparse infill of layer 3", self.changed("infill 3", lambda l: l[:-1]))
        self.assertIn("Ironing of layer 3", self.changed("infill 3", lambda l: [*l, "; FEATURE: Ironing", *printed([(120, 120), (121, 120)])]))
        self.assertIn("settings", self.found(plate(50), sparse_infill_density="16%"))
        self.assertTrue(any(f.startswith("filament: ") for f in self.changed("layer 3", lambda l: [*l, "G1 E5 F300"])))

    def test_one_official_slice_has_to_agree_on_everything(self):
        def told_apart(seed, infill, lift):
            parts = dict(plate(seed))
            parts["infill 3"] = parts["infill 3"] if infill else parts["infill 3"][:-1]
            parts["layer 3"] = [*parts["layer 3"], *([] if lift else ["G1 Z0.8", "G1 Z0.6"])]
            return self.slice(list(parts.items()))
        officials = [told_apart(1, True, False), told_apart(2, False, True)]
        self.assertEqual([], variation.fuzzy_walls(officials, self.smooth, told_apart(3, True, False)))
        self.assertEqual(1, len(variation.fuzzy_walls(officials, self.smooth, told_apart(3, True, True))))

    def test_what_follows_the_walls_may_differ(self):
        self.assertEqual([], self.changed("layer 3", lambda l: [*l, "M106 S100", "M204 S5000", "M73 P9 R1", "G1 X10 Y10 F42000"]))

    def test_distance_from_an_arc(self):
        quarter = ((0.0, 1.0), (1.0, 0.0), (0.0, 0.0), 0.05)
        for point, want in (((0.9, 0.9), math.hypot(0.9, 0.9) - 1), ((1.3, 0.01), math.hypot(1.3, 0.01) - 1), ((0.0, 0.0), 1), ((-1.0, 0.0), math.sqrt(2))):
            self.assertAlmostEqual(want, variation.away(point, quarter))
        self.assertAlmostEqual(math.pi / 2, variation.length(quarter))

    def test_limits_come_from_the_settings(self):
        limits = variation.Limits(json.dumps(SETTINGS).encode())
        self.assertEqual((0.06, 0.0315, 0.3904), tuple(round(x, 4) for x in (limits.gap, limits.same_line, limits.moved)))
        self.assertLess(variation.Limits(json.dumps({**SETTINGS, "fuzzy_skin_thickness": "0.1"}).encode()).moved, 0.2)


if __name__ == "__main__":
    unittest.main()
