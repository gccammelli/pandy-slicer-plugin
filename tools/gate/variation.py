"""How far a slice may differ from the official ones where the official build itself never repeats (known-differences.json).

Each comparison takes the official slices of a case, the official slice of the same plate without what varies, and one of
the engine's. It returns what it can't excuse. One and the same official slice has to agree on everything at once. It
fails closed: a feature or a command that isn't named here has to be the same. The limits come from the slicer's settings
and code and from the rounding of G-code, not from how far the engine's slices happen to be off."""
import json
import math
import re
import zipfile
from collections import Counter, defaultdict

PLATE = re.compile(r"Metadata/plate_\d+\.gcode$")
SETTINGS = "Metadata/project_settings.config"
WORD = re.compile(r"([A-Z])(-?\d*\.?\d+)")
MOVES = ("G0", "G1", "G2", "G3")
FOLLOWS = ("M73", "M106", "M204")  # progress, fan, acceleration: they follow a layer's walls and how long it takes
ESTIMATE = re.compile(r"; (model printing time|total filament (length|volume|weight))\b")
WALLS = ("Outer wall", "Overhang wall")  # moved at random; which of the two a piece is depends on where it was moved to
# The same lines, begun elsewhere, because the slicer goes on from where it ended the random walls. The last also varies
# by a bug of upstream's (equivalence/README.md, Determinism).
SAME_LINE = ("Inner wall", "Gap infill", "Floating vertical shell")
ROUNDING = 0.0015     # mm between two printed points: three decimals each, and doubles
E_ROUNDING = 0.000005  # mm of filament: five decimals
TOTAL = 0.005         # a coarse limit on the whole plate's filament, on top of the exact ones
CELL = 1.0


class Slice:
    """What a sliced file prints, by layer and feature."""
    def __init__(self, path):
        with zipfile.ZipFile(path) as z:
            plates = [n for n in z.namelist() if PLATE.search(n)]
            if len(plates) != 1:
                raise ValueError(f"{len(plates)} plates")
            self.settings, lines = z.read(SETTINGS), z.read(plates[0]).decode().splitlines()
        lines = [l.strip() for l in lines if l.strip()]
        first = next((i for i, l in enumerate(lines) if l.startswith("; CHANGE_LAYER")), None)
        if first is None:
            raise ValueError("no layers")
        last = max(i for i, l in enumerate(lines) if l.startswith("; FEATURE:"))
        if lines[last] != "; FEATURE: Custom":
            raise ValueError("no end G-code")
        steady = lambda part: [l for l in part if not l.startswith("M73") and not ESTIMATE.match(l)]
        self.start, self.end = steady(lines[:first]), steady(lines[last:])
        self.layers = []                       # of each: its height and thickness, as the slicer notes them
        self.commands, self.heights = [], []   # everything but moves and FOLLOWS, in order; the heights the nozzle goes to
        self.pieces = defaultdict(Counter)     # (layer, feature) -> printed lines and arcs, with their filament
        self.printed_at = defaultdict(set)     # (layer, feature) -> the heights its lines are printed at
        self.total = 0.0                       # filament, what is pulled back taken off
        x = y = 0.0
        z = next((float(w["Z"]) for l in reversed(lines[:first]) if l.startswith(MOVES) and "Z" in (w := dict(WORD.findall(l.split(";")[0][2:])))), None)
        feature = None
        for line in lines[first:last]:
            if line.startswith(";"):
                if line.startswith("; CHANGE_LAYER"):
                    self.layers.append([]); self.commands.append([]); self.heights.append(set())
                elif line.startswith(("; Z_HEIGHT:", "; LAYER_HEIGHT:")):
                    self.layers[-1].append(line)
                elif line.startswith("; FEATURE:"):
                    feature = line[10:].strip()
                continue
            code = line.split(";")[0].strip()
            op = code.split()[0]
            if op not in MOVES:
                if op not in FOLLOWS and op != "G17":  # G17 only names the plane of the lift after it
                    self.commands[-1].append(code)
                continue
            words = dict(WORD.findall(code[2:]))
            to = float(words.get("X", x)), float(words.get("Y", y))
            e = float(words.get("E", 0))
            if "Z" in words:
                z = float(words["Z"])
                self.heights[-1].add(z)
            self.total += e
            if e > 0 and to != (x, y):
                centre = (round(x + float(words.get("I", 0)), 3), round(y + float(words.get("J", 0)), 3)) if op in ("G2", "G3") else None
                self.printed_at[len(self.layers), "walls" if feature in WALLS else feature].add(z)
                self.pieces[len(self.layers), feature][(*sorted(((x, y), to)), centre, e)] += 1
            x, y = to


def length(piece) -> float:
    (a, b, centre, _) = piece
    if centre is None:
        return math.dist(a, b)
    r, chord = math.dist(a, centre), math.dist(a, b)
    return 2 * r * math.asin(min(1, chord / 2 / r)) if r else chord


def middle(piece):
    """Halfway along a line or an arc (of at most half a circle, as the slicer writes them)."""
    a, b, centre, _ = piece
    m = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    if centre is None or math.dist(m, centre) < 1e-6:
        return m
    s = math.dist(a, centre) / math.dist(m, centre)
    return centre[0] + (m[0] - centre[0]) * s, centre[1] + (m[1] - centre[1]) * s


class Limits:
    """In mm, from the settings of the official slice."""
    def __init__(self, settings: bytes):
        s = json.loads(settings)
        def number(key):
            value = s[key][0] if isinstance(s[key], list) else s[key]
            return float(value.rstrip("%")) / 100 * number("nozzle_diameter") if value.endswith("%") else float(value)
        # A closed line is clipped by this where it closes (GCode.cpp, extrude_loop), so what is beside the gap has the
        # nearest printed point up to half of it further along.
        self.gap = number("seam_gap")
        # LayerRegion::simplify_loop fits arcs and leaves out points as long as the line stays within this.
        resolution = number("resolution")
        self.same_line = max(self.gap / 2, 2 * resolution) + ROUNDING
        # FuzzySkin.cpp moves points of the wall by up to the thickness, at right angles to it. The line from one to the
        # next cuts the corners between them. Their places on the wall are up to 3/4 + 1/2 of the point distance apart, and
        # 3/8 more where the wall closes. A line of length L that turns by an angle stays within L/2 * sin(angle/2) of
        # its chord. The test's torus has 64 sides of 1.07 mm and more: two corners at most in that length.
        thickness, apart = number("fuzzy_skin_thickness"), 1.625 * number("fuzzy_skin_point_distance")
        corner = apart / 2 * math.sin(math.radians(360 / 64))
        self.moved = math.hypot(thickness + corner + 2 * resolution + ROUNDING, self.gap / 2)
        # A wall that isn't moved is only clipped and simplified otherwise.
        self.still = math.hypot(2 * resolution + ROUNDING, self.gap / 2)
        # An arc stands for a line that keeps within the resolution of it, and whose filament it takes. The line's points are
        # at least 3/4 of the point distance apart, so zigzag makes it longer by up to (2r/d)^2/2.
        self.resolution, self.zigzag = resolution, (2 * resolution / (0.75 * number("fuzzy_skin_point_distance"))) ** 2 / 2

    def slack(self, piece) -> float:
        """How far the length that a piece's filament is for may be from the piece's own."""
        a, _, centre, _ = piece
        if centre is None:
            return ROUNDING
        # Its chords make the line shorter, by a share of angle^2/24 each. None spans more than the arc does, or bulges by
        # more than the resolution: angle^2/8 * radius.
        radius = max(math.dist(a, centre), 1e-6)
        chord = min((length(piece) / radius) ** 2, 8 * self.resolution / radius) / 24
        return ROUNDING + (self.zigzag + chord) * length(piece)


def away(p, piece) -> float:
    """How far [p] is from a printed line or arc."""
    a, b, centre, _ = piece
    if centre is not None:
        turn = lambda q: math.atan2(q[1] - centre[1], q[0] - centre[0])
        apart = lambda q: abs((turn(q) - turn(middle(piece)) + math.pi) % (2 * math.pi) - math.pi)
        beside = apart(p) <= apart(a) + 1e-9  # beside the arc, not past one of its ends
        return abs(math.dist(p, centre) - math.dist(a, centre)) if beside else min(math.dist(p, a), math.dist(p, b))
    d = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1]) / (d[0] ** 2 + d[1] ** 2)))
    return math.dist(p, (a[0] + t * d[0], a[1] + t * d[1]))


def farthest(pieces, others, reach: float) -> float:
    """The largest distance of [pieces]' ends and middles from [others]; inf if one is over [reach]."""
    grid = defaultdict(set)
    for o in others:
        (ax, ay), (bx, by), (mx, my) = o[0], o[1], middle(o)
        for cx in range(int((min(ax, bx, mx) - reach) // CELL), int((max(ax, bx, mx) + reach) // CELL) + 1):
            for cy in range(int((min(ay, by, my) - reach) // CELL), int((max(ay, by, my) + reach) // CELL) + 1):
                grid[cx, cy].add(o)
    worst = 0.0
    for piece in pieces:
        for p in (piece[0], piece[1], middle(piece)):
            near = min((away(p, o) for o in grid[int(p[0] // CELL), int(p[1] // CELL)]), default=math.inf)
            if near > reach:
                return math.inf
            worst = max(worst, near)
    return worst


def everything(pieces):
    """Each printed piece as often as it is printed."""
    return list(pieces.elements())


def loops(pieces) -> list:
    """The closed lines [pieces] make up: each one simple line, from one side of its gap to the other. None if they don't."""
    at = defaultdict(list)
    for i, p in enumerate(pieces):
        at[p[0]].append(i); at[p[1]].append(i)
    if any(len(i) > 2 for i in at.values()):
        return None
    left, found = set(range(len(pieces))), []
    while left:
        chain, todo = [], [left.pop()]
        while todo:
            i = todo.pop(); chain.append(i)
            for end in pieces[i][:2]:
                for other in at[end]:
                    if other in left:
                        left.remove(other); todo.append(other)
        found.append([pieces[i] for i in chain])
    return found


def ends(loop) -> list:
    count = Counter(e for p in loop for e in p[:2])
    return [e for e, n in count.items() if n == 1]


def flow(slice_: Slice, feature: str, first: bool) -> float:
    """The filament per mm of a feature whose lines all have one width. Over all its straight pieces, so that the
    rounding of each averages out."""
    straight = [p for (layer, f), ps in slice_.pieces.items() if f == feature and (layer == 1) == first for p in everything(ps) if p[2] is None]
    return sum(p[3] for p in straight) / sum(map(length, straight)) if straight else 0.0


def walls_differ(smooth: Counter, official: Counter, ours: Counter, limits: Limits):
    """What is wrong with a layer's walls: each has to follow a smooth one, one to one, and be fuzzy where the official
    slice's is. Not all are: the first layer isn't, nor a second wall that counts as an outer one."""
    wanted = loops(everything(smooth))
    if wanted is None:
        raise ValueError("the smooth walls aren't simple lines")
    fuzzy = []
    for pieces in (official, ours):
        found, moved = loops(everything(pieces)), []
        if found is None or len(found) != len(wanted):
            return f"{'no simple lines' if found is None else f'{len(found)} walls'}, not {len(wanted)} walls"
        for wall in wanted:
            near = lambda reach: [f for f in found if max(farthest(f, wall, reach), farthest(wall, f, reach)) < math.inf]
            close = near(limits.still)
            moved.append(not close)
            close = close or near(limits.moved)
            if len(close) != 1:
                return f"{len(close)} walls where one belongs"
            found.remove(close[0])
            end = ends(close[0])
            if len(end) != 2 or math.dist(*end) > limits.gap + ROUNDING:
                return "a wall that doesn't close"
        fuzzy.append(moved)
    return None if fuzzy[0] == fuzzy[1] else "a wall is fuzzy and shouldn't be, or the other way round"


def filament_differs(pieces, per_mm: float, limits: Limits) -> bool:
    """Whether a piece, or all together, have more or less filament than their length needs."""
    over, allowed = 0.0, 0.0
    for p in pieces:
        off, slack = p[3] - per_mm * length(p), E_ROUNDING + per_mm * limits.slack(p)
        if abs(off) > slack:
            return True
        over, allowed = over + off, allowed + slack
    return abs(over) > allowed


def differences(official: Slice, smooth: Slice, ours: Slice) -> list:
    """What of [ours] isn't as in this one official slice, apart from what may vary."""
    out = [name for name in ("settings", "start", "end") if getattr(official, name) != getattr(ours, name)]
    if official.layers != ours.layers:
        return [*out, "layers"]
    out += [f"commands of layer {n}" for n, (a, b) in enumerate(zip(official.commands, ours.commands), 1) if a != b]
    out += [f"heights of layer {n}" for n, (a, b) in enumerate(zip(official.heights, ours.heights), 1) if a != b]
    # A line can't be printed at the height of a lift. Every feature of a layer has its own heights, the walls theirs together.
    out += [f"height of layer {n}'s {f}" for n, f in sorted(official.printed_at.keys() | ours.printed_at.keys(), key=str)
            if official.printed_at.get((n, f)) != ours.printed_at.get((n, f))]
    limits = Limits(official.settings)
    for layer, feature in sorted(official.pieces.keys() | ours.pieces.keys(), key=str):
        if feature in WALLS:
            continue
        a, b = official.pieces.get((layer, feature), Counter()), ours.pieces.get((layer, feature), Counter())
        if a == b:
            continue
        if feature in SAME_LINE and a and b and max(farthest(a, b, limits.same_line), farthest(b, a, limits.same_line)) < math.inf:
            # Each piece's filament and length are rounded.
            slack = sum(E_ROUNDING + p[3] / length(p) * ROUNDING for c in (a, b) for p in everything(c))
            if abs(sum(p[3] for p in everything(a)) - sum(p[3] for p in everything(b))) <= slack:
                continue
        out.append(f"{feature} of layer {layer}")
    per_mm = {(f, first): flow(official, f, first) for f in WALLS for first in (True, False)}
    for layer in range(1, len(official.layers) + 1):
        walls = [sum((x.pieces.get((layer, f), Counter()) for f in WALLS), Counter()) for x in (smooth, official, ours)]
        if wrong := walls_differ(*walls, limits):
            out.append(f"walls of layer {layer}: {wrong}")
        out += [f"filament of layer {layer}'s {f}" for f in WALLS if filament_differs(everything(ours.pieces.get((layer, f), Counter())), per_mm[f, layer == 1], limits)]
    if abs(ours.total - official.total) > TOTAL * official.total:
        out.append(f"filament: {ours.total:.2f} mm in total, not {official.total:.2f}")
    return out


def fuzzy_walls(officials: list, smooth: Slice, ours: Slice) -> list:
    """Fuzzy skin moves the outer wall at random. Speeds, fan, acceleration, travel and estimates follow."""
    return min((differences(o, smooth, ours) for o in officials), key=len)


# name -> (the comparison, the setting that makes the slice vary: the plate is also sliced officially without it)
COMPARISONS = {"fuzzy-walls": (fuzzy_walls, "fuzzy_skin")}
