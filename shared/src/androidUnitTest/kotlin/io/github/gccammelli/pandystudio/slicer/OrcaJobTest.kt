package io.github.gccammelli.pandystudio.slicer

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class OrcaJobTest {
    @Test fun matchesInputsAcceptedByOfficialOrcaWithStrictMode() {
        val fixture = Json.parseToJsonElement(javaClass.classLoader!!.getResourceAsStream("orca-job-parity.json")!!
            .bufferedReader().use { it.readText() }).jsonObject
        val profiles = fixture.getValue("profiles").jsonObject
        val library = PresetLibrary(ProfileSource { profiles[it]?.jsonPrimitive?.content })
        val model = byteArrayOf(1, 2, 3)
        val job = SliceJob(model, "Bambu Lab X1 Carbon 0.4 nozzle", "0.20mm Standard @BBL X1C",
            listOf("Bambu PLA Basic @BBL X1C"), printerIncludes = library.includes("Bambu Lab X1 Carbon 0.4 nozzle"))
        val actual = OrcaJob.files(job, library)
        assertContentEquals(model, actual.getValue("model.3mf"))
        fixture.getValue("expected").jsonObject.forEach { (name, expected) ->
            assertEquals(expected, Json.parseToJsonElement(actual.getValue(name).decodeToString()), name)
        }
        // Orca's user-registry version requirement must not alter the Bambu input format.
        assertFalse("version" in Json.parseToJsonElement(job.resolvedFiles(library).getValue("machine.json").decodeToString()).jsonObject)
    }

    /** The X1 Carbon's own G-code, sliced with [overrides]: the time-lapse G-code before and after. */
    private fun timelapse(vararg overrides: Pair<String, String>, template: String? = null) = printerSetting("time_lapse_gcode", *overrides, template = template)

    /** What the X1 Carbon's printer file says for [key], before and after. */
    private fun printerSetting(key: String, vararg overrides: Pair<String, String>, template: String? = null): Pair<String, String> {
        val fixture = Json.parseToJsonElement(javaClass.classLoader!!.getResourceAsStream("orca-job-parity.json")!!
            .bufferedReader().use { it.readText() }).jsonObject
        val profiles = fixture.getValue("profiles").jsonObject
        val library = PresetLibrary(ProfileSource { profiles[it]?.jsonPrimitive?.content })
        val includes = library.includes("Bambu Lab X1 Carbon 0.4 nozzle").let { i -> template?.let { i + ("time_lapse_gcode" to Setting.One(it)) } ?: i }
        val job = SliceJob(byteArrayOf(1), "Bambu Lab X1 Carbon 0.4 nozzle", "0.20mm Standard @BBL X1C", listOf("Bambu PLA Basic @BBL X1C"),
            overrides.associate { (k, v) -> k to Setting.One(v) }, printerIncludes = includes)
        fun gcode(files: Map<String, ByteArray>) = Json.parseToJsonElement(files.getValue("machine.json").decodeToString())
            .jsonObject.getValue(key).jsonPrimitive.content
        return gcode(job.resolvedFiles(library)) to gcode(OrcaJob.files(job, library))
    }

    @Test fun aSmoothTimelapseNamesTheHeightOutsideWhatThePrinterMaySkip() {
        // By object too: a single object is sliced that way.
        for (settings in listOf(arrayOf("timelapse_type" to "1"), arrayOf("timelapse_type" to "1", "print_sequence" to "by object"))) {
            val (own, sent) = timelapse(*settings)
            assertEquals("G1 Z{layer_z + 0.4} F1200", sent.removePrefix(own.trimEnd()).substringBefore(';').trim(), settings.toList().toString())
            assertTrue(sent.lastIndexOf("\nG1 Z{layer_z + 0.4}") > sent.lastIndexOf("\nM623"), "after the block")
        }
    }

    @Test fun otherTimelapsesKeepThePrintersOwnGcode() {
        for (settings in listOf(emptyArray(), arrayOf("timelapse_type" to "0"))) {
            val (own, sent) = timelapse(*settings); assertEquals(own, sent, settings.toList().toString())
        }
        // It ends above the layer, so Orca names the height itself.
        val above = "M622 J1\nG1 Z{max_layer_z + 3.0} F1200\nM623"
        assertEquals(above to above, timelapse("timelapse_type" to "1", template = above))
    }

    @Test fun theFirstLayerScanIsSwitchedOffInThePrinterWhereTheJobAsksForIt() {
        assertEquals("1" to "0", printerSetting("scan_first_layer", "print_sequence" to "by object", "scan_first_layer" to "0"))
        // Never on, and never by itself.
        for (settings in listOf(emptyArray(), arrayOf("print_sequence" to "by object"), arrayOf("scan_first_layer" to "1")))
            assertEquals("1" to "1", printerSetting("scan_first_layer", *settings), settings.toList().toString())
    }

    @Test fun substitutedSettingsCannotBeAcceptedAsSuccessfulSlices() {
        assertTrue(OrcaJob.outcome("""{"return_code":0,"warnings":[]}""")!!.ok)
        assertFalse(OrcaJob.outcome("""{"return_code":0,"warnings":[{"class":"config_value_substituted"}]}""")!!.ok)
        assertFalse(OrcaJob.outcome("""{"return_code":0}""")!!.ok)
        assertFalse(OrcaJob.outcome("""{"return_code":-5,"warnings":[]}""")!!.ok)
    }

    @Test fun warningsAboutTheModelDontRefuseTheSlice() {
        val floating = """{"class":"slicing_warning_non_critical","plate_id":1,"text":"It seems object a has floating regions."}"""
        assertTrue(OrcaJob.outcome("""{"return_code":0,"warnings":[$floating]}""")!!.ok)
        assertFalse(OrcaJob.outcome("""{"return_code":0,"warnings":[$floating,{"class":"config_value_substituted"}]}""")!!.ok)
        assertFalse(OrcaJob.outcome("""{"return_code":0,"warnings":["x"]}""")!!.ok)
        for (text in listOf("", ",\"text\":null", ",\"text\":\" \"", ",\"text\":{}"))
            assertFalse(OrcaJob.outcome("""{"return_code":0,"warnings":[{"class":"slicing_warning_non_critical"$text}]}""")!!.ok, text)
        assertFalse(OrcaJob.outcome("""{"return_code":0,"warnings":[{"text":"no class"}]}""")!!.ok)
    }

    @Test fun registryNamesMatchGeneratedPresetsForMultipleFilaments() {
        assertEquals(mapOf(
            "user/default/machine/case printer.json" to "machine.json",
            "user/default/process/case process.json" to "process.json",
            "user/default/filament/case filament 1.json" to "filament1.json",
            "user/default/filament/case filament 2.json" to "filament2.json",
        ), OrcaJob.presetLinks(2))
    }
}
