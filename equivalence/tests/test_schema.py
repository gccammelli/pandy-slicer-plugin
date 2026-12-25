"""The schema's texts are what upstream wrote: escapes read, UTF-8 kept."""
from pandy_equiv.schema import parse, unescape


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
