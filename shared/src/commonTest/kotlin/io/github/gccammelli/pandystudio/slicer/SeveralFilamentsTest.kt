package io.github.gccammelli.pandystudio.slicer

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** A job with several filaments says their colours, and on two nozzles which one prints each. */
class SeveralFilamentsTest {
    private val schema = Schema(emptyMap(), Layout(emptyList(), emptyList()))
    private fun parse(extra: String, filaments: String = """["PLA","PETG"]""") =
        PluginJob.parse("""{"version":1,"printer":"P","process":"Q","filaments":$filaments$extra}""", byteArrayOf(1), schema)
    private val noPlate = PresetLibrary(ProfileSource { if (it == "profiles/BBL.json") "{}" else null })
    private val library = PresetLibrary(ProfileSource { path -> when (path) {
        "profiles/BBL.json" -> """{"machine_list":[{"name":"One","sub_path":"one.json"},{"name":"Two","sub_path":"two.json"},{"name":"Rack","sub_path":"rack.json"}],"process_list":[{"name":"Q","sub_path":"q.json"}],
            "filament_list":[{"name":"F","sub_path":"f.json"},{"name":"Thick","sub_path":"thick.json"}]}"""
        "profiles/BBL/one.json" -> """{"name":"One","type":"machine","printable_area":["0x0","256x0","256x256","0x256"],"nozzle_diameter":["0.4"],"min_layer_height":["0.08"]}"""
        "profiles/BBL/two.json" -> """{"name":"Two","type":"machine","printable_area":["0x0","350x0","350x320","0x320"],"nozzle_diameter":["0.4","0.4"]}"""
        "profiles/BBL/rack.json" -> """{"name":"Rack","type":"machine","printable_area":["0x0","350x0","350x320","0x320"],"nozzle_diameter":["0.4","0.4"],"extruder_max_nozzle_count":["1","6"]}"""
        "profiles/BBL/q.json" -> """{"name":"Q","type":"process","enable_prime_tower":"1","layer_height":"0.2","prime_tower_width":"60"}"""
        "profiles/BBL/f.json" -> """{"name":"F","type":"filament","filament_prime_volume":["30"],"filament_prime_volume_nc":["60"]}"""
        "profiles/BBL/thick.json" -> """{"name":"Thick","type":"filament","filament_prime_volume":["70"],"filament_prime_volume_nc":["60"]}"""
        else -> null
    } })
    private fun job(vararg filaments: String, printer: String = "One", map: List<Int>? = null, overrides: List<Map<String, Setting>> = emptyList(), own: Boolean = false) =
        SliceJob(byteArrayOf(1), printer, "Q", filaments.toList(), filamentOverrides = overrides, plateHeight = 20.0, filamentMap = map, ownLayers = own)
    private fun back(job: SliceJob) = job.arguments(library).single { it.startsWith("--wipe-tower-y=") }.substringAfter('=').toInt()

    @Test fun coloursAndNozzlesGoToTheCommandLine() {
        val job = parse(""","filament_colors":["#FFFFFF","#212121"],"filament_map":["2","1"]""")
        assertEquals(listOf("--load-settings", "machine.json;process.json", "--load-filaments", "filament1.json;filament2.json",
            "--filament-colour", "#FFFFFF;#212121", "--filament-map-mode", "Manual", "--filament-map", "2,1",
            "--arrange", "0", "--slice", "0", "--export-3mf", "out.gcode.3mf", "model.3mf"), job.arguments(noPlate))
    }

    @Test fun aJobWithoutThemHasTheSameArgumentsAsEver() {
        val job = parse("")
        assertNull(job.filamentColors); assertNull(job.filamentMap)
        assertEquals(emptyList(), job.arguments(noPlate).filter { it.startsWith("--filament") })
    }

    @Test fun jobsThatDifferInThemAreDifferent() {
        val job = parse("")
        assertNotEquals(job, job.copy(filamentColors = listOf("#FFFFFF", "#212121")))
        assertNotEquals(job, job.copy(filamentMap = listOf(1, 2)))
        assertNotEquals(job, job.copy(ownLayers = true))
    }

    @Test fun anythingButOneColourAndOneNozzleForEachFilamentIsRefused() {
        for (bad in listOf("[]", """["#FFFFFF"]""", """["#FFFFFF","#FFFFFF","#FFFFFF"]""", """["#FFFFFF","white"]""", """["#FFFFFF","#FFF"]""", """["#FFFFFF","#FFFFFFFF"]""",
            """["#FFFFFF","#FF;--x"]""", """["#FFFFFF",1]""", """["#FFFFFF",null]""", "\"#FFFFFF\"", "{}", "null"))
            assertFailsWith<IllegalArgumentException>(bad) { parse(""","filament_colors":$bad""") }
        for (bad in listOf("[]", """["1"]""", """["1","2","1"]""", """["0","1"]""", """["1","3"]""", """["1","-1"]""", """["1","x"]""", "[1,2]", """["1",["2"]]""", "\"1\"", "null"))
            assertFailsWith<IllegalArgumentException>(bad) { parse(""","filament_map":$bad""") }
    }

    private val settings = Schema(mapOf("nozzle_temperature" to OptionDef("coInts"), "post_process" to OptionDef("coStrings")), Layout(emptyList(), emptyList()))
    private fun changed(overrides: String) =
        PluginJob.parse("""{"version":1,"printer":"One","process":"Q","filaments":["F","Thick"],"filament_overrides":$overrides}""", byteArrayOf(1), settings)
    private fun temperatures(job: SliceJob) = listOf(1, 2).map { n ->
        Regex(""""nozzle_temperature": \[\s*"(\d+)"""").find(job.resolvedFiles(library).getValue("filament$n.json").decodeToString())?.groupValues?.get(1)
    }

    @Test fun eachFilamentHasSettingsOfItsOwn() {
        assertEquals(listOf("215", "250"), temperatures(changed("""[{"nozzle_temperature":["215"]},{"nozzle_temperature":["250"]}]""")))
        assertEquals(listOf(null, "250"), temperatures(changed("""[{},{"nozzle_temperature":["250"]}]""")))
        assertEquals(listOf("215", "215"), temperatures(changed("""{"nozzle_temperature":["215"]}""")), "one object is for all filaments")
        assertEquals(changed("{}"), parse("", """["F","Thick"]""").copy(printer = "One"), "none changed")
        assertNotEquals(changed("""[{},{"nozzle_temperature":["250"]}]"""), changed("""[{"nozzle_temperature":["250"]},{}]"""))
    }

    @Test fun settingsThatDontFitTheFilamentsOrAreBlockedAreRefused() {
        for (bad in listOf("[]", "[{}]", "[{},{},{}]", "[{},null]", """[{},"x"]""", "null", "\"x\"", """[{},{"post_process":["x"]}]""", """[{"unknown":["1"]},{}]"""))
            assertFailsWith<Exception>(bad) { changed(bad) }
        assertFailsWith<IllegalArgumentException> { job("F", "F", overrides = listOf(emptyMap())) }
        assertFailsWith<IllegalArgumentException>("also when the job wasn't parsed") {
            job("F", "F", overrides = listOf(emptyMap(), mapOf("post_process" to Setting.One("x")))).resolvedFiles(library)
        }
    }

    @Test fun onlyAPrinterWithTwoNozzlesTakesAMap() {
        job("F", "F", printer = "Two", map = listOf(1, 2)).checkNozzles(library)
        assertEquals("The printer has one nozzle for all filaments.", assertFailsWith<IllegalArgumentException> { job("F", "F", map = listOf(1, 1)).checkNozzles(library) }.message)
    }

    @Test fun theTowersRoomFollowsWhatTheFilamentsPrimeWith() {
        assertEquals(220, back(job("F", "F")), "two ordinary filaments: the place they always had")
        assertTrue(back(job("F", "Thick")) < 220)
        assertTrue(back(job("F", "Thick")) > back(job("Thick", "Thick")), "each filament counts with its own volume")
        assertEquals(back(job("Thick", "Thick")), back(job("F", "F", overrides = List(2) { mapOf("filament_prime_volume" to Setting.Many(listOf("70"))) })), "a user's change goes first")
        assertEquals(back(job("F", "Thick")), back(job("F", "F", overrides = listOf(emptyMap(), mapOf("filament_prime_volume" to Setting.Many(listOf("70")))))), "for its own filament only")
        assertEquals(320 - 37, back(job("F", "F", printer = "Two", map = listOf(1, 2))), "a change of nozzles takes a little more")
        assertTrue(back(job("F", "F", "F")) < 220)
        assertTrue(back(job("F", "F", printer = "Rack")) < back(job("F", "F", printer = "Two")), "changing between an extruder's own nozzles primes more")
        assertTrue(back(job("F", "F", "F", "F", own = true)) < back(job("F", "F", "F", "F")), "thin layers of its own need more passes")
    }
}
