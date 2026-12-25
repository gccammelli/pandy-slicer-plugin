package io.github.gccammelli.pandystudio.slicer

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** A job can say which nozzle flow type each extruder has; the slicer then slices for it (issue gccammelli/pandy#142). */
class NozzleVolumeTypeTest {
    private val schema = Schema(mapOf("wall_loops" to OptionDef("coInt")), Layout(emptyList(), emptyList()))
    private val base = """{"version":1,"printer":"Bambu Lab X2D 0.4 nozzle","process":"0.20mm Standard @BBL X2D","filaments":["PLA"]"""
    /** Profiles without this printer: its plate, and so the prime tower's place ([PlacementTest]), is not known. */
    private val noPlate = PresetLibrary(ProfileSource { if (it == "profiles/BBL.json") "{}" else null })
    private fun parse(extra: String) = PluginJob.parse("$base$extra}", byteArrayOf(1), schema)

    @Test fun anOldJobHasNoVolumeTypesAndTheSameArguments() {
        val job = parse("")
        assertNull(job.nozzleVolumeTypes)
        assertEquals(listOf("--load-settings", "machine.json;process.json", "--load-filaments", "filament1.json",
            "--arrange", "0", "--slice", "0", "--export-3mf", "out.gcode.3mf", "model.3mf"), job.arguments(noPlate))
    }

    @Test fun volumeTypesGoToTheCommandLineOnePerExtruderLeftFirst() {
        val job = parse(""","nozzle_volume_type":["High Flow","Standard"]""")
        assertEquals(listOf("High Flow", "Standard"), job.nozzleVolumeTypes)
        assertEquals(listOf("--load-settings", "machine.json;process.json", "--load-filaments", "filament1.json",
            "--nozzle-volume-type", "High Flow,Standard", "--arrange", "0", "--slice", "0", "--export-3mf", "out.gcode.3mf", "model.3mf"), job.arguments(noPlate))
        for (t in SliceJob.NOZZLE_VOLUME_TYPES) assertEquals(listOf(t), parse(""","nozzle_volume_type":["$t"]""").nozzleVolumeTypes)
    }

    @Test fun anythingButTheKnownTypesIsRefused() {
        for (bad in listOf("[]", "[\"High Flow\",\"High Flow\",\"High Flow\"]", "[\"Hybrid\"]", "[\"Extra High Flow\"]", "[\"high flow\"]",
            "[\"High Flow,Standard\"]", "[\"Standard --slice\"]", "[1]", "[null]", "[[\"High Flow\"]]", "\"High Flow\"", "{}", "null")) {
            val e = assertFailsWith<IllegalArgumentException>(bad) { parse(""","nozzle_volume_type":$bad""") }
            assertEquals("Invalid nozzle volume type.", e.message, bad)
        }
        assertFailsWith<IllegalArgumentException> { SliceJob(byteArrayOf(1), "P", "Q", listOf("F"), nozzleVolumeTypes = listOf("Hybrid")) }
        assertFailsWith<IllegalArgumentException> { SliceJob(byteArrayOf(1), "P", "Q", listOf("F"), nozzleVolumeTypes = emptyList()) }
    }

    @Test fun theListMustHaveOneEntryPerExtruderOfThePrinter() {
        val files = mapOf(
            "profiles/BBL.json" to """{"machine_list":[{"name":"Dual","sub_path":"machine/Dual.json"},{"name":"Single","sub_path":"machine/Single.json"}],
                "process_list":[{"name":"Proc","sub_path":"process/Proc.json"}],"filament_list":[{"name":"PLA","sub_path":"filament/PLA.json"}]}""",
            "profiles/BBL/machine/Dual.json" to """{"name":"Dual","type":"machine","nozzle_diameter":["0.4","0.4"]}""",
            "profiles/BBL/machine/Single.json" to """{"name":"Single","type":"machine","nozzle_diameter":["0.4"]}""",
            "profiles/BBL/process/Proc.json" to """{"name":"Proc","type":"process"}""",
            "profiles/BBL/filament/PLA.json" to """{"name":"PLA","type":"filament"}""",
        )
        val lib = PresetLibrary(ProfileSource { files[it] })
        fun job(printer: String, types: List<String>?) = SliceJob(byteArrayOf(1), printer, "Proc", listOf("PLA"), nozzleVolumeTypes = types)
        assertTrue(job("Dual", listOf("High Flow", "Standard")).resolvedFiles(lib).isNotEmpty())
        assertTrue(job("Single", listOf("High Flow")).resolvedFiles(lib).isNotEmpty())
        assertTrue(job("Dual", null).resolvedFiles(lib).isNotEmpty())
        val e = assertFailsWith<IllegalArgumentException> { job("Dual", listOf("High Flow")).resolvedFiles(lib) }
        assertEquals("The nozzle volume types don't match the printer's 2 extruder(s).", e.message)
        assertFailsWith<IllegalArgumentException> { job("Single", listOf("High Flow", "High Flow")).resolvedFiles(lib) }
        // A process override of nozzle_diameter changes the extruder count the engine sees.
        val twoNozzles = mapOf("nozzle_diameter" to Setting.Many(listOf("0.4", "0.4")))
        assertFailsWith<IllegalArgumentException> {
            SliceJob(byteArrayOf(1), "Single", "Proc", listOf("PLA"), twoNozzles, nozzleVolumeTypes = listOf("High Flow")).resolvedFiles(lib)
        }
        assertTrue(SliceJob(byteArrayOf(1), "Single", "Proc", listOf("PLA"), twoNozzles, nozzleVolumeTypes = listOf("High Flow", "Standard")).resolvedFiles(lib).isNotEmpty())
        // The volume types are a command-line option only: no preset file carries them.
        assertTrue(job("Dual", listOf("High Flow", "High Flow")).files().values.none { it.decodeToString().contains("nozzle_volume_type") })
    }
}
