"""The settings pages hold every option Tab.cpp adds, whichever of its helpers adds it."""
import pytest
from pandy_equiv.layout import ORCA_NOT_SHOWN, ORCA_UNKNOWN, build, check, tabs

SRC = '''
void TabPrint::build()
{
    auto page = add_options_page(L("Quality"), "empty");
        auto optgroup = page->new_optgroup(L("Layer height"), L"param_layer_height");
        append_nozzle_scaled_option(optgroup, "layer_height", "layer-height");
        append_multi_nozzle_auto_line(optgroup, "wall_loops");
        optgroup->append_single_option_line("seam_gap", "Seam");
        create_line_with_widget(optgroup.get(), "compatible_printers", "", nullptr);
}

void TabFilament::build_filament_page(const PageShp& page)
{
        auto optgroup = page->new_optgroup(L("Basic information"), L"param_information");
        optgroup->append_single_option_line("filament_vendor");
}

void TabFilament::build()
{
    build_filament_page(add_options_page(L("Filament"), "spool"));
    auto page = add_options_page(L("Cooling"), "empty");
        m_fan = build_aux_fan_group(L("Auxiliary part cooling fan"),
                                    "first_x_layer_fan_speed", "additional_cooling_fan_speed");
}

void Tab::other() {}
'''

OPTIONS = ['layer_height', 'wall_loops', 'seam_gap', 'filament_vendor', 'first_x_layer_fan_speed', 'additional_cooling_fan_speed', 'compatible_printers', 'not_in_the_tabs']


def test_every_helper_is_read():
    assert build(SRC, "TabPrint") == [{"page": "Quality", "groups": [{"title": "Layer height", "options": ["layer_height", "wall_loops", "seam_gap"]}]}]
    assert build(SRC, "TabFilament") == [
        {"page": "Filament", "groups": [{"title": "Basic information", "options": ["filament_vendor"]}]},
        {"page": "Cooling", "groups": [{"title": "Auxiliary part cooling fan", "options": ["first_x_layer_fan_speed", "additional_cooling_fan_speed"]}]}]
    for tab in ("TabPrint", "TabFilament"):
        check(SRC, tab, build(SRC, tab), OPTIONS)


@pytest.mark.parametrize("name", ["append_some_new_line", "build_some_line", "add"])
def test_an_unknown_helper_is_an_error_not_a_lost_setting(name):
    src = SRC.replace("append_nozzle_scaled_option", name)
    with pytest.raises(SystemExit, match="layer_height"):
        check(src, "TabPrint", build(src, "TabPrint"), OPTIONS)


def test_an_option_the_schema_doesnt_know_is_an_error():
    with pytest.raises(SystemExit, match="TabFilament: options the schema doesn't have: filament_vendor"):
        tabs(SRC, [o for o in OPTIONS if o != "filament_vendor"])
    tabs(SRC, [o for o in OPTIONS if o != "filament_vendor"], unknown={"filament_vendor"})


def test_broken_page_texts_are_an_error():
    with pytest.raises(SystemExit, match="UTF-8"):
        tabs(SRC.replace("Basic information", "Basic \u00c2\u00b0 information"), OPTIONS)


def test_orcas_buttons_are_its_own():
    """OrcaSlicer opens a window for the ramming speeds and adds its plugins' settings in a loop. Bambu Studio does neither."""
    src = SRC.replace('optgroup->append_single_option_line("filament_vendor");', """optgroup->append_single_option_line("filament_vendor");
        create_line_with_widget(optgroup.get(), "filament_ramming_parameters", "", nullptr);
        optgroup->append_single_option_line("filament_plugin_config_overrides");""")
    options = [*OPTIONS, "filament_ramming_parameters"]
    out = tabs(src, options, not_shown=ORCA_NOT_SHOWN, unknown=ORCA_UNKNOWN)
    assert out["filament"][0]["groups"][0]["options"] == ["filament_vendor", "filament_plugin_config_overrides"]
    with pytest.raises(SystemExit, match="filament_ramming_parameters"):
        tabs(src, options, unknown=ORCA_UNKNOWN)
    with pytest.raises(SystemExit, match="filament_plugin_config_overrides"):
        tabs(src, options, not_shown=ORCA_NOT_SHOWN)
