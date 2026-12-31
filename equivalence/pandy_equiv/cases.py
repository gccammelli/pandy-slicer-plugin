"""Test cases. A case is a plate of generated models, a printer, a process and filaments (Bambu's system presets),
plus setting overrides applied the way a user's edited preset applies them: a user preset that inherits the system
one. materialise() turns a case into input files and the exact command line given to every runner.

Suites:
  smoke   every printer model, its default process and Bambu PLA Basic, on a mixed plate; plus multi-colour,
          multi-object and multi-plate projects.
  sweep   every process and filament option in schema.json, one at a time, at each of its interesting values
          (both booleans, every enum choice, min, max, and values around the default), on the feature plate.
  random  seeded random combinations of many overrides at once; any seed can be re-run exactly.
Invalid values are kept on purpose: the engine must then fail exactly like the reference does."""
import hashlib
import json
import math
import random
from functools import lru_cache
from pathlib import Path

from . import models

HERE = Path(__file__).resolve().parent
SCHEMA = json.loads((HERE.parent / "schema.json").read_text())
PROFILES = HERE.parent / "profiles.json"   # written by `run.py profiles` from the reference's resources

PRINTERS = {k: tuple(v) for k, v in json.loads(PROFILES.read_text())["printers"].items()} if PROFILES.exists() else {}


# The plate is sliced as placed, so the layout itself must be printable. Objects printed one after another need room for
# the toolhead between them.
CENTRE = (128.0, 128.0)
BY_LAYER_SPACING = 70.0
BY_OBJECT_SPACING = 125.0
COLOURS = ["#FFFFFF", "#D32F2F", "#1E88E5", "#212121"]
# PrimeTowerTest in the app expects the same number.
FOUR_FILAMENTS_ROOM = 44
FEATURES = ("overhangs", "bridge", "tube", "thin")


def plate(*names, overrides=None):
    """Objects in a grid centred on a 256 mm bed; materialise() moves them to the middle of the case's printer."""
    by_object = (overrides or {}).get("print_sequence") == "by object"
    if by_object and len(names) > 4:
        raise ValueError("At most four objects fit on the plate when printed one after another")
    spacing = BY_OBJECT_SPACING if by_object else BY_LAYER_SPACING
    columns = math.ceil(math.sqrt(len(names)))
    rows = math.ceil(len(names) / columns)
    return [{"model": n, "x": CENTRE[0] + (i % columns - (columns - 1) / 2) * spacing,
             "y": CENTRE[1] + (i // columns - (rows - 1) / 2) * spacing, "filament": 1} for i, n in enumerate(names)]


def printed_with(objects, *filaments):
    """The same plate with each object printed with the filament of that number (1 is the first)."""
    return [{**o, "filament": f} for o, f in zip(objects, filaments, strict=True)]


def fits(objects, area) -> bool:
    """Whether every object of a plate() stands within a printer's area (_area()) once it is moved to its middle."""
    for o in objects:
        vertices = models.MODELS[o["model"]]().v
        for axis in (0, 1):
            size = max(v[axis] for v in vertices) - min(v[axis] for v in vertices)
            if abs(o["xy"[axis]] - CENTRE[axis]) + size / 2 > (area[axis + 2] - area[axis]) / 2:
                return False
    return True


# Bumped whenever materialise() changes what the slicer gets for the same case. Version 3 resolves complete
# printer, process and filament profiles and records their values in the case identity. Version 4 slices the plate as
# placed, as the app does, instead of letting the slicer rearrange it.
INPUT_FORMAT = 4
BLOCKED_OPTIONS = {"post_process", "filename_format", "gcode_substitutions"}


@lru_cache(maxsize=1)
def preset_library():
    from . import profiles
    resources = HERE.parents[1] / "build" / "reference" / "resources"
    if not (resources / "profiles" / "BBL").is_dir():
        raise FileNotFoundError(f"Missing pinned Bambu Studio resources at {resources}")
    return profiles.Presets(resources)


def resolved_profiles(case: dict) -> dict:
    lib = preset_library()
    clean = lambda values: {k: v for k, v in values.items() if k not in BLOCKED_OPTIONS}
    return {"machine": clean(lib.resolve(case["printer"])), "process": clean(lib.resolve(case["process"])),
            "filaments": [clean(lib.resolve(f)) for f in case["filaments"]]}


def random_identity() -> str:
    """Of the programs that fix the random numbers: official slices made with others don't count."""
    return hashlib.sha256(b"".join(p.name.encode() + p.read_bytes() for p in sorted((HERE / "fixed_random").glob("*.c")))).hexdigest()


def case_id(case: dict) -> str:
    body = json.dumps({"format": INPUT_FORMAT, "resolved_profiles": resolved_profiles(case),
                       "model_generator_sha256": hashlib.sha256(Path(models.__file__).read_bytes()).hexdigest(),
                       "benchy_sha256": models.BENCHY_SHA256 if any(o["model"] == "benchy" for o in case["objects"]) else None,
                       **({"random": random_identity()} if case.get("seeds") else {}),
                       **{k: v for k, v in case.items() if k not in ("id", "note")}}, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def make(printer="X1 Carbon", objects=None, overrides=None, filament_overrides=None, filaments=None, process=None, note="", args=None,
         nozzle_volume_type=None, seeds=None, colours=None, filament_map=None, tower_room=None):
    """[nozzle_volume_type]: the flow type of each extruder, left first, as SliceJob.nozzleVolumeTypes passes it.
    [colours] and [filament_map]: each filament's colour and nozzle, as SliceJob passes them. The colours decide how much is flushed.
    [tower_room]: what the app's PrimeTower keeps free behind the prime tower's corner, where that is more than for a low plate.
    [seeds]: the case uses random numbers. Both sides slice it once for each seed, with the same numbers (runners.py)."""
    p, default_process, pla = PRINTERS[printer]
    if nozzle_volume_type:
        args = [*(args or []), "--nozzle-volume-type", ",".join(nozzle_volume_type)]
    if colours:
        args = [*(args or []), "--filament-colour", ";".join(colours)]
    if filament_map:
        args = [*(args or []), "--filament-map-mode", "Manual", "--filament-map", ",".join(map(str, filament_map))]
    c = {"printer": p, "process": process or default_process, "filaments": filaments or [pla],
         "objects": objects or plate(*FEATURES, overrides=overrides), "process_overrides": overrides or {},
         "filament_overrides": filament_overrides or {}, "args": args or [], "note": note, **({"seeds": list(seeds)} if seeds else {}),
         **({"tower_room": tower_room} if tower_room else {})}
    c["id"] = case_id(c)
    return c


def smoke():
    cases = [make(k, note=f"{k}: default process, PLA, feature plate") for k in PRINTERS]
    cases += [
        make("X1 Carbon", plate("cube", "cylinder", "sphere", "torus", "gear"), note="five objects"),
        make("X1 Carbon", plate("tower"), note="tall thin tower (cooling, minimum layer time)"),
        make("X1 Carbon", plate("sphere"), overrides={"enable_support": "1", "support_type": "tree(auto)"}, note="tree supports"),
        make("X1 Carbon", plate("overhangs"), overrides={"enable_support": "1", "support_type": "normal(auto)"}, note="normal supports"),
        make("X1 Carbon", plate("cube", "cylinder"), filaments=["Bambu PLA Basic @BBL X1C", "Bambu PETG HF @BBL X1C"],
             note="two filaments (prime tower)"),
        make("X1 Carbon", printed_with(plate("cube", "cylinder"), 1, 2), filaments=["Bambu PLA Basic @BBL X1C", "Bambu PLA Matte @BBL X1C"],
             colours=COLOURS[:2], note="two filaments, each printing an object"),
        make("X1 Carbon", printed_with(plate("cube", "cylinder"), 1, 2), filaments=["Bambu PLA Basic @BBL X1C"] * 2,
             colours=COLOURS[:2], filament_overrides=[{"nozzle_temperature": ["230"]}, {}], note="two filaments, the first with a temperature of its own"),
        make("P1S", printed_with(plate("cube", "cylinder", "cube", "cylinder"), 1, 2, 3, 4), filaments=[PRINTERS["P1S"][2]] * 4,
             colours=COLOURS, tower_room=FOUR_FILAMENTS_ROOM, note="four filaments, a deep prime tower"),
        make("A1", plate("cube"), overrides={"spiral_mode": "1", "wall_loops": "1", "top_shell_layers": "0", "sparse_infill_density": "0%"}, note="vase mode"),
        make("X1 Carbon", plate("cube", "cube", "cube", overrides={"print_sequence": "by object"}), overrides={"print_sequence": "by object"}, note="sequential printing"),
        make("X1 Carbon", plate("sphere"), overrides={"ironing_type": "top"}, note="ironing"),
        # Moves the outer wall at random. The detection is off as in smoke_stable(), or the plate also varies for that reason.
        make("X1 Carbon", plate("torus"), overrides={"fuzzy_skin": "all", "detect_floating_vertical_shell": "0"}, note="fuzzy skin, the same random numbers",
             seeds=(1, 2, 3)),
        make("X1 Carbon", plate("cylinder"), overrides={"wall_generator": "arachne"}, note="Arachne walls"),
        make("X1 Carbon", plate("cylinder"), overrides={"wall_generator": "classic"}, note="classic walls"),
        make("H2D", plate("cube", "cylinder"), filaments=[PRINTERS["H2D"][2]] * 2, note="H2D two nozzles"),
        make("H2D", printed_with(plate("cube", "cylinder"), 1, 2), filaments=[PRINTERS["H2D"][2]] * 2, colours=COLOURS[:2],
             note="H2D, a filament for each object"),
        make("H2D", printed_with(plate("cube", "cylinder"), 1, 2), filaments=[PRINTERS["H2D"][2]] * 2, colours=COLOURS[:2], filament_map=[1, 2],
             note="H2D, the first filament on the left nozzle"),
        make("X2D", nozzle_volume_type=["High Flow", "High Flow"], note="X2D, two High Flow nozzles"),
        make("X2D", plate("cube", "cylinder"), filaments=[PRINTERS["X2D"][2]] * 2, nozzle_volume_type=["High Flow", "Standard"],
             note="X2D, High Flow left and Standard right"),
        make("H2S", nozzle_volume_type=["High Flow"], note="H2S, one High Flow nozzle"),
        *varying(),
    ]
    return cases


def varying():
    """Smoke cases that smoke_stable() leaves out, because the official build doesn't repeat them with floating-shell detection
    off either: 8 different outputs in 20 runs, for a reason we don't know (README.md, "Determinism")."""
    return [make("X2D", printed_with(plate("cube", "cylinder"), 1, 2), filaments=[PRINTERS["X2D"][2]] * 2, nozzle_volume_type=["High Flow", "Standard"],
                 colours=COLOURS[:2], note="X2D, a filament for each object")]


def smoke_stable():
    """The smoke cases with floating-shell detection off: the official build repeats these exactly (README.md,
    "Determinism"), so a candidate must give the same bytes on the first try. Fuzzy skin has it off already."""
    keys, left_out = {v: k for k, (v, *_) in PRINTERS.items()}, {c["id"] for c in varying()}
    return [make(keys[c["printer"]], c["objects"], {**c["process_overrides"], "detect_floating_vertical_shell": "0"},
                 c["filament_overrides"], c["filaments"], c["process"], f"{c['note']}, floating shells off", c["args"], tower_room=c.get("tower_room"))
            for c in smoke() if not c.get("seeds") and c["id"] not in left_out] + [c for c in smoke() if c.get("seeds")]


def _values(key: str, default):
    """Interesting values of [key] given its schema and its default in the case's process or filament preset."""
    s = SCHEMA.get(key)
    if not s or s.get("readonly") or key in BLOCKED_OPTIONS:
        return []
    t = s["type"]
    vector = t.endswith("s") and t not in ("coPercents",) or t in ("coPercents",)
    scalar = default[0] if isinstance(default, list) and default else default
    out = []
    if t in ("coBool", "coBools"):
        out = ["0" if str(scalar) in ("1", "true") else "1"]
    elif t in ("coEnum", "coEnums"):
        out = [v for v in s.get("enum", []) if v != scalar]
    elif t in ("coInt", "coInts", "coFloat", "coFloats", "coPercent", "coPercents", "coFloatOrPercent", "coFloatsOrPercents"):
        pct = str(scalar).endswith("%")
        try:
            d = float(str(scalar).rstrip("%"))
        except ValueError:
            return []
        cands = {d * 0.5, d * 1.5, d + 1}
        if "min" in s:
            cands.add(s["min"])
        if "max" in s and s["max"] < 1e5:
            cands.add(s["max"])
        cands.discard(d)
        isint = t.startswith("coInt")
        for v in sorted(cands):
            v = int(round(v)) if isint else round(v, 4)
            out.append(f"{v}%" if pct else str(v))
        out = list(dict.fromkeys(out))
    if vector:
        n = len(default) if isinstance(default, list) and default else 1
        return [[v] * n for v in out]
    return out


def sweep(printer="X1 Carbon"):
    prof = json.loads(PROFILES.read_text())
    p, proc, fil = PRINTERS[printer]
    cases = []
    for key, default in sorted(prof["process"][proc].items()):
        for v in _values(key, default):
            cases.append(make(printer, overrides={key: v}, note=f"process {key}={v}"))
    for key, default in sorted(prof["filament"][fil].items()):
        for v in _values(key, default):
            cases.append(make(printer, filament_overrides={key: v}, note=f"filament {key}={v}"))
    return cases


def random_cases(seed: int, count: int, printer=None, per_case=12):
    prof = json.loads(PROFILES.read_text())
    rng = random.Random(seed)
    cases = []
    for i in range(count):
        pk = printer or rng.choice(sorted(PRINTERS))
        p, proc, fil = PRINTERS[pk]
        choices = []
        for key, default in sorted(prof["process"][proc].items()):
            choices += [("p", key, v) for v in _values(key, default)]
        for key, default in sorted(prof["filament"][fil].items()):
            choices += [("f", key, v) for v in _values(key, default)]
        picked = {}
        for kind, key, v in rng.sample(choices, min(per_case, len(choices))):
            picked.setdefault((kind, key), v)
        overrides = {k: v for (kind, k), v in picked.items() if kind == "p"}
        # Benchy is a large real-world model covered by its own slow suite and matrix row.
        names = rng.sample(sorted(k for k in models.MODELS if k != "benchy"), rng.randint(1, 3))
        objs = plate(*names, overrides=overrides)
        # Printed one after another, wide models stand too far apart for a small plate: both sides would only refuse it.
        while len(names) > 1 and not fits(objs, _area(preset_library().resolve(p)["printable_area"])):
            names.pop()
            objs = plate(*names, overrides=overrides)
        cases.append(make(pk, objects=objs, overrides=overrides,
                          filament_overrides={k: v for (kind, k), v in picked.items() if kind == "f"},
                          note=f"random seed {seed} #{i}"))
    return cases


def _area(outline):
    """(min x, min y, max x, max y) of an outline such as ["0x0", "256x0", "256x256", "0x256"], or None if it isn't one."""
    try:
        points = [(float(x), float(y)) for x, y in (p.strip().split("x") for p in outline)]
    except ValueError:
        return None
    if len(points) < 3:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def placement_arguments(machine: dict, room=36) -> list:
    """The app's Placement.arguments(): no rearranging, and a place for the prime tower on the printer's plate."""
    plate = _area(machine.get("printable_area") or [])
    if not plate:
        return ["--arrange", "0"]
    areas = [plate] + [a for a in (_area(o.split(",")) for o in machine.get("extruder_printable_area") or []) if a]
    left, back = max(a[0] for a in areas), min(a[3] for a in areas)
    return ["--arrange", "0", f"--wipe-tower-x={math.ceil(left + 15)}", f"--wipe-tower-y={math.floor(back - room)}"]


def filament_overrides(case: dict, index: int) -> dict:
    """The changes to filament [index] (from 0): the case's one map for every filament, or its own from a list with one each."""
    changes = case["filament_overrides"]
    if not isinstance(changes, list):
        return changes
    if len(changes) != len(case["filaments"]):
        raise ValueError(f"{len(changes)} maps of filament overrides for {len(case['filaments'])} filaments")
    return changes[index]


def materialise(case: dict, d: Path) -> list:
    """Writes the case's input files into [d] and returns the slicer arguments (relative to [d])."""
    d.mkdir(parents=True, exist_ok=True)
    changes = [filament_overrides(case, i) for i in range(len(case["filaments"]))]
    if any(BLOCKED_OPTIONS.intersection(c) for c in [case["process_overrides"], *changes]):
        raise ValueError("The case contains an option blocked by the app")
    resolved = resolved_profiles(case)
    left, front, right, back = _area(resolved["machine"].get("printable_area") or []) or (0, 0, 256, 256)
    dx, dy = (left + right) / 2 - CENTRE[0], (front + back) / 2 - CENTRE[1]
    objs = []
    for i, o in enumerate(case["objects"]):
        x, y = o["x"] + dx, o["y"] + dy
        mesh = models.MODELS[o["model"]]()
        if o["model"] == "benchy":
            mesh, placement = models.editor_placement(mesh, x, y)
            objs.append(("3DBenchy", mesh, placement))
        else:
            objs.append((f"{o['model']}_{i + 1}", mesh, models.centred(mesh, x, y)))
    models.write_3mf(d / "model.3mf", objs, [o["filament"] for o in case["objects"]])
    machine = {**resolved["machine"], "type": "machine", "name": "case printer", "from": "User", "inherits": case["printer"],
               "printer_settings_id": "case printer"}
    process = {**resolved["process"], "type": "process", "name": "case process", "from": "User", "inherits": case["process"],
               "print_settings_id": "case process", "compatible_printers": [case["printer"]], **case["process_overrides"]}
    (d / "machine.json").write_text(json.dumps(machine, indent=1))
    (d / "process.json").write_text(json.dumps(process, indent=1))
    fil_files = []
    for i, f in enumerate(case["filaments"], start=1):
        name = f"case filament {i}"
        fil = {**resolved["filaments"][i - 1], "type": "filament", "name": name, "from": "User", "inherits": f, "filament_settings_id": [name],
               "compatible_printers": [case["printer"]], **changes[i - 1]}
        (d / f"filament{i}.json").write_text(json.dumps(fil, indent=1))
        fil_files.append(f"filament{i}.json")
    (d / "case.json").write_text(json.dumps(case, indent=1, sort_keys=True))
    return ["--load-settings", "machine.json;process.json", "--load-filaments", ";".join(fil_files),
            *case["args"], *placement_arguments(resolved["machine"], case.get("tower_room", 36)), "--slice", "0", "--export-3mf", "out.gcode.3mf", "model.3mf"]
