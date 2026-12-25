"""The schema's texts are what upstream wrote: escapes read, UTF-8 kept."""
import json
from pathlib import Path

import pytest

from pandy_equiv.schema import check, check_texts, parse, unescape


def test_utf8_survives_and_c_escapes_are_read():
    assert unescape("°C") == "°C"
    assert unescape("mm³/s²") == "mm³/s²"
    assert unescape("∆°C") == "∆°C"
    assert unescape(r"line\nnext \"quoted\" back\\slash") == 'line\nnext "quoted" back\\slash'
    assert unescape(r"\xB0 and \101") == "° and A"
    # OrcaSlicer writes some texts with universal character names.
    assert unescape(r"it\u2019s \U00002103") == "it’s ℃"


def test_parse_keeps_the_degree_sign():
    src = '''
    def = this->add("support_threshold_angle", coInt);
    def->label = L("Threshold angle");
    def->sidetext = L("°");
    def->min = 0;
    def->max = 90;
    '''
    option = parse(src)["support_threshold_angle"]
    assert option["sidetext"] == "°"
    assert option["label"] == "Threshold angle"
    assert (option["min"], option["max"]) == (0.0, 90.0)


def test_choices_are_read_however_upstream_fills_them():
    src = '''
    auto def_top = def = this->add("top", coEnum);
    def->enum_values.push_back("a"); def->enum_values.push_back("b");
    def->enum_labels.push_back(L("A")); def->enum_labels.push_back(L("B"));
    def                = this->add("sub", coEnum);
    def->enum_values   = def_top->enum_values;
    def->enum_labels   = def_top->enum_labels;
    def = this->add("face", coEnums);
    def->enum_values.emplace_back(L("left_right"));
    def->enum_labels.emplace_back(L("Left and right"));
    def = this->add("mode", coEnum);
    def->enum_values = { "none", "a}b" };
    def->enum_labels = {L("None"), L("A "
                                     "or B")};
    def = this->add("number", coInt);
    '''
    schema = parse(src)
    assert schema["sub"] == schema["top"] == {"type": "coEnum", "enum": ["a", "b"], "enum_labels": ["A", "B"]}
    assert (schema["face"]["enum"], schema["face"]["enum_labels"]) == (["left_right"], ["Left and right"])
    assert (schema["mode"]["enum"], schema["mode"]["enum_labels"]) == (["none", "a}b"], ["None", "A or B"])
    check(schema)
    with pytest.raises(SystemExit, match="other"):
        check(parse(src + 'def = this->add("other", coEnum); def->enum_values = something(else);'))


def test_a_text_in_several_literals_is_read_whole():
    src = '''def = this->add("tip", coFloat);
    def->tooltip = L("A thicker tip is "
                     "stronger, \\"but\\" "   "marks more.\\n");
    def->label = L("Tip"); def->sidetext = "mm";'''
    option = parse(src)["tip"]
    assert option["tooltip"] == 'A thicker tip is stronger, "but" marks more.\n'
    assert (option["label"], option["sidetext"]) == ("Tip", "mm")


def test_the_schema_in_the_app_has_every_choice():
    check(json.loads((Path(__file__).resolve().parents[1] / "schema.json").read_text(encoding="utf-8")))


def test_u8_literals_are_read():
    # OrcaSlicer writes most units so.
    src = '''def = this->add("angle", coFloat);
    def->sidetext = u8"°";
    def->tooltip = L(u8"At 45° " "or \\u2103");
    def = this->add("speed", coFloat);
    def->sidetext = L(u8"mm/s² or %");'''
    schema = parse(src)
    assert (schema["angle"]["sidetext"], schema["angle"]["tooltip"], schema["speed"]["sidetext"]) == ("°", "At 45° or ℃", "mm/s² or %")


def test_limits_are_read_however_upstream_writes_them():
    src = '''const int max_temp = 360; const int min_print_temp = 165;
    def = this->add("nozzle_temperature", coInts); def->min = min_print_temp; def->max = max_temp;
    def = this->add("ooze", coInt); def->min = -max_temp; def->max = max_temp;
    def = this->add("gap", coFloat); def->min = 0.01f; def->max = 1e3;
    def = this->add("shift", coFloat); def->min = -.5; def->max = 2.; def->max_literal = 10;
    def = this->add("free", coFloat);'''
    schema = parse(src)
    assert {k: (v.get("min"), v.get("max")) for k, v in schema.items()} == {
        "nozzle_temperature": (165.0, 360.0), "ooze": (-360.0, 360.0), "gap": (0.01, 1000.0), "shift": (-0.5, 2.0), "free": (None, None)}


@pytest.mark.parametrize("limit", ["other_temp", "max_temp / 2", "get_limit()", "twice"])
def test_a_limit_that_cant_be_read_is_an_error(limit):
    src = f'const int max_temp = 360; const int twice = 1; const int twice = 2; def = this->add("heat", coInt); def->max = {limit};'
    with pytest.raises(SystemExit, match="heat: max"):
        parse(src)


def test_an_option_ends_where_a_loop_adds_others():
    src = '''def = this->add("seam", coBool);
    def->label = L("Seam");
    for (auto &axis : axes) { def = this->add("machine_max_" + axis.name, coFloats); def->sidetext = L("mm/s"); def->min = 0; }'''
    assert parse(src) == {"seam": {"type": "coBool", "label": "Seam"}}


@pytest.mark.parametrize("name", ["schema.json", "layout.json"])
def test_the_apps_texts_are_not_broken(name):
    text = (Path(__file__).resolve().parents[1] / name).read_text(encoding="utf-8")
    check_texts(json.loads(text))
    assert "Â" not in text


def test_broken_texts_are_found():
    for broken in ("°", "mm/s²", "it’s"):
        with pytest.raises(SystemExit, match="read wrongly"):
            check_texts({"x": {"sidetext": broken.encode().decode("latin-1" if "’" not in broken else "cp1252")}})
    check_texts({"x": {"sidetext": "°, mm³/s², ∆℃, it’s"}})
