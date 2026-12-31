package io.github.gccammelli.pandystudio.slicer

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFails

class PluginJobTest {
    private val schema = Schema(mapOf("wall_loops" to OptionDef("coInt"), "post_process" to OptionDef("coStrings")), Layout(emptyList(), emptyList()))
    private val job = """{"version":1,"printer":"A1 mini","process":"0.20 Standard","filaments":["PLA"],"process_overrides":{"wall_loops":"3"}}"""
    @Test fun editorJobPreservesInputs() {
        val model = byteArrayOf(1, 2, 3)
        val parsed = PluginJob.parse(job, model, schema)
        assertEquals(SliceJob(model, "A1 mini", "0.20 Standard", listOf("PLA"), mapOf("wall_loops" to Setting.One("3"))).files().keys, parsed.files().keys)
        assertEquals(Setting.One("3"), parsed.processOverrides["wall_loops"])
    }
    /** The limits in the schema are for what someone types. A value from before a limit was known goes to the slicer as it
     *  is, which refuses it itself with a reason, or slices. */
    @Test fun valuesOutsideTheLimitsAreNeitherChangedNorRefused() {
        val limited = Schema(mapOf("wall_loops" to OptionDef("coInt", min = 1.0, max = 10.0), "nozzle_temperature" to OptionDef("coInts", min = 165.0, max = 360.0)),
            Layout(emptyList(), emptyList()))
        for (value in listOf("0", "150", "400")) {
            val request = job.replace("""{"wall_loops":"3"}""", """{"wall_loops":"$value"},"filament_overrides":{"nozzle_temperature":["$value"]}""")
            val parsed = PluginJob.parse(request, byteArrayOf(1), limited)
            assertEquals(Setting.One(value), parsed.processOverrides["wall_loops"])
            assertEquals(Setting.Many(listOf(value)), parsed.filamentOverrides.single()["nozzle_temperature"])
            assertEquals(true, "\"$value\"" in parsed.files().getValue("process.json").decodeToString())
            assertEquals(true, "\"$value\"" in parsed.files().getValue("filament1.json").decodeToString())
        }
    }
    @Test fun rejectsBlockedSettingsAndPathPresets() {
        assertFails { PluginJob.parse(job.replace("wall_loops", "post_process"), byteArrayOf(1), schema) }
        assertFails { PluginJob.parse(job.replace("A1 mini", "../machine"), byteArrayOf(1), schema) }
        assertFails { PluginJob.parse(job.replace("\"version\":1", "\"version\":2"), byteArrayOf(1), schema) }
    }
}
