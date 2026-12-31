package io.github.gccammelli.pandystudio.slicer

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The room the prime tower gets, against towers both official engines printed (Bambu Studio 02.09.02.65, OrcaSlicer 2.5.4). */
class PrimeTowerTest {
    private val smooth = "timelapse_type" to "1"
    private fun tower(height: Double?, vararg settings: Pair<String, String>, filaments: Int = 1): PrimeTower {
        val values = mapOf("enable_prime_tower" to "1") + settings
        return PrimeTower(filaments, height) { key -> values[key]?.let { Setting.One(it) } }
    }
    private fun plate(x: Int, y: Int = x, vararg more: Pair<String, List<String>>) =
        Preset("P", "machine", (mapOf("printable_area" to listOf("0x0", "${x}x0", "${x}x$y", "0x$y")) + more).mapValues { Setting.Many(it.value) })
    private fun near(expected: Double, actual: Double) = assertEquals(expected, actual, 1e-9)

    @Test fun theLeastDepthIsTheEnginesTable() {
        for ((height, depth) in mapOf(0.0 to 5.0, 5.0 to 5.0, 52.5 to 12.5, 100.0 to 20.0, 175.0 to 30.0, 250.0 to 40.0, 300.0 to 50.0, 350.0 to 60.0, 900.0 to 60.0))
            near(depth, PrimeTower.depth(height))
    }

    @Test fun onlyPlatesWithATowerNeedRoom() {
        assertTrue(tower(10.0, smooth).printed)
        assertTrue(tower(10.0, filaments = 2).printed)
        assertFalse(tower(10.0, "spiral_mode" to "1", filaments = 2).printed)
        assertFalse(PrimeTower(2, 10.0) { null }.printed, "off is the engines' default")
        assertFalse(tower(10.0, "enable_wrapping_detection" to "1").printed, "a printer without the area for it")
        assertTrue(PrimeTower(1, 10.0) { when (it) { "enable_prime_tower", "enable_wrapping_detection" -> Setting.One("1"); "wrapping_exclude_area" -> Setting.Many(listOf("1x1", "2x1", "2x2", "1x2")); else -> null } }.printed)
        assertFalse(tower(10.0).printed)
        assertFalse(tower(10.0, smooth, "enable_prime_tower" to "0", filaments = 2).printed)
        assertEquals(15 to 220, Placement.place(plate(256), tower(250.0)), "one filament without a tower: the same G-code as ever")
    }

    /** Height to how far the printed tower reached behind its corner. */
    @Test fun everyMeasuredTowerFitsWithAMillimetreToSpare() {
        val fixed = mapOf(20 to 12.7, 50 to 18.6, 100 to 27.5, 105 to 28.2, 150 to 34.2, 180 to 38.2, 200 to 40.9, 250 to 47.5, 256 to 48.7, 340 to 65.5)
        val automatic = mapOf(20 to 11.3, 50 to 19.6, 100 to 32.6, 150 to 39.2, 200 to 45.9, 250 to 52.6, 261 to 54.8, 325 to 67.6)
        fun check(what: String, height: Int, reached: Double, t: PrimeTower) = assertTrue(maxOf(36.0, t.behind) >= reached + 1, "$what at $height: ${t.behind}")
        for ((h, d) in fixed) check("brim 3", h, d, tower(h.toDouble(), smooth, "prime_tower_brim_width" to "3"))
        for ((h, d) in automatic) check("automatic brim", h, d, tower(h.toDouble(), smooth, "prime_tower_brim_width" to "-1"))
        for ((h, d) in mapOf(20 to 32.7, 150 to 33.9, 180 to 38.0, 200 to 40.6, 250 to 47.3)) check("two filaments", h, d, tower(h.toDouble(), filaments = 2))
        for ((h, d) in mapOf(20 to 34.0, 50 to 35.2, 100 to 40.4, 150 to 39.8, 180 to 41.6, 250 to 50.6, 320 to 63.7))   // X2D, H2D, H2D Pro
            check("two filaments on two nozzles, automatic brim", h, d, PrimeTower(2, h.toDouble()) { when (it) {
                "enable_prime_tower" -> Setting.One("1"); "prime_tower_brim_width" -> Setting.One("-1"); "nozzle_diameter" -> Setting.Many(listOf("0.4", "0.4")); else -> null } })
        for ((setting, one, two) in listOf(Triple("prime_tower_brim_width" to "0", 31.0, 30.2), Triple("prime_tower_brim_width" to "8", 39.2, 38.4),
            Triple("prime_tower_rib_wall" to "0", 30.1, 30.3), Triple("wipe_tower_wall_type" to "cone", 30.1, 30.3), Triple("wipe_tower_wall_type" to "rib", 34.2, 33.4),
            Triple("prime_tower_rib_width" to "4", 32.1, 30.5), Triple("wipe_tower_extra_rib_length" to "20", 48.2, 47.2), Triple("prime_tower_extra_rib_length" to "20", 48.2, 47.2),
            Triple("prime_tower_fillet_wall" to "0", 37.1, 36.3), Triple("wipe_tower_fillet_wall" to "0", 37.1, 36.3), Triple("raft_layers" to "20", 35.0, 34.1))) {
            check("$setting", 150, one, tower(150.0, smooth, setting)); check("$setting, two filaments", 150, two, tower(150.0, setting, filaments = 2))
        }
    }

    /**
     * How far towers reached behind their corner when every filament is changed on the first layers, on both engines and low
     * plates (OrcaSlicer 2.5.5): filaments, layer height, nozzle, what they prime with.
     */
    @Test fun towersOfManyFilamentsFit() {
        fun behind(n: Int, layer: Double, nozzle: Double = 0.4, prime: Double = 30.0, vararg more: Pair<String, String>, own: Boolean = false) =
            PrimeTower(n, 20.0, List(n) { prime }, own) { (mapOf("enable_prime_tower" to "1", "layer_height" to "$layer", "nozzle_diameter" to "$nozzle", "prime_tower_width" to "60") + more)[it]?.let { v -> Setting.One(v) } }.behind
        fun check(reached: Double, room: Double, what: String) = assertTrue(room >= reached + 1 && room <= reached + 21, "$what: $room for $reached")
        for ((n, reached) in mapOf(3 to 27.6, 4 to 32.1, 6 to 42.3, 8 to 47.1, 16 to 72.3)) check(reached, behind(n, 0.2), "$n filaments")
        for ((n, reached) in mapOf(4 to 47.7, 8 to 73.1, 16 to 106.1)) check(reached, behind(n, 0.08), "$n filaments, 0.08 mm")
        check(41.0, behind(4, 0.12), "0.12 mm"); check(32.1, behind(4, 0.28), "0.28 mm")
        check(42.9, behind(4, 0.1, 0.2), "0.2 nozzle"); check(28.6, behind(4, 0.3, 0.6), "0.6 nozzle"); check(23.6, behind(4, 0.4, 0.8), "0.8 nozzle")
        check(54.6, behind(4, 0.2, prime = 100.0), "a prime volume of 100")
        check(45.5, behind(4, 0.2, more = arrayOf("prime_tower_infill_gap" to "300%")), "a wide gap")
        check(32.1, behind(4, 0.2, more = arrayOf("prime_tower_width" to "35")), "a narrow tower")
        fun narrow(width: String) = behind(3, 0.2, more = arrayOf("prime_tower_width" to width, "prime_tower_rib_wall" to "0"))
        assertTrue(narrow("10") > narrow("20") + 1, "a tower without ribs narrower than 20 mm is deeper still")
        assertTrue(narrow("4") > narrow("10") + 1, "and narrower than 10 mm")
        assertTrue(behind(2, 0.2, own = true) > behind(2, 0.2) + 5, "two filaments and objects with their own layer heights")
        assertTrue(behind(2, 0.2, more = arrayOf("prime_tower_line_width" to "3")) > behind(2, 0.2) + 3, "two filaments and wide lines")
        check(24.2, behind(4, 0.2, more = arrayOf("prime_tower_rib_wall" to "0", "wipe_tower_wall_type" to "rectangle")), "no ribs")
        for ((n, reached) in mapOf(4 to 34.5, 8 to 54.0)) check(reached, PrimeTower(n, 20.0, List(n) { 30.0 }) { when (it) {
            "enable_prime_tower" -> Setting.One("1"); "prime_tower_width" -> Setting.One("60"); "nozzle_diameter" -> Setting.Many(listOf("0.4", "0.4")); else -> null } }.behind, "$n filaments on two nozzles")
        assertEquals(behind(4, 0.08), behind(4, 0.2, own = true), "layers of its own may be as thin as the printer's thinnest")
        assertEquals(behind(4, 0.12), behind(4, 0.2, more = arrayOf("initial_layer_print_height" to "0.12")), "the first layer counts too")
        assertEquals(behind(4, 0.12), behind(4, 0.12, more = arrayOf("initial_layer_print_height" to "0.2")), "a thicker first layer changes nothing")
        assertEquals(behind(2, 0.2), behind(2, 0.08), "two filaments keep the place that was measured for them")
        assertTrue(behind(2, 0.06) > behind(2, 0.08))
    }

    @Test fun twoFilamentsThatPrimeMuchOnThinLayersNeedMoreRoom() {
        fun behind(prime: Double, layer: Double, vararg more: Pair<String, String>) = PrimeTower(2, 20.0, List(2) { prime }) {
            (mapOf("enable_prime_tower" to "1", "layer_height" to "$layer", "prime_tower_width" to "35") + more)[it]?.let { v -> Setting.One(v) } }.behind
        val measured = behind(30.0, 0.2)
        for ((prime, layer) in listOf(30.0 to 0.08, 45.0 to 0.2, 45.0 to 0.12)) assertEquals(measured, behind(prime, layer), "$prime at $layer")
        for ((prime, layer) in listOf(31.0 to 0.08, 45.0 to 0.08, 45.0 to 0.1)) assertTrue(behind(prime, layer) > measured + 1, "$prime at $layer: ${behind(prime, layer)}")
        assertTrue(behind(31.0, 0.08, "prime_tower_rib_wall" to "0", "wipe_tower_wall_type" to "rectangle") > measured)
        assertTrue(behind(30.0, 0.2, "prime_tower_infill_gap" to "300%") > measured + 1, "lines far apart")
        // A layer thicker than the line is wide leaves no tower to slice: the job is refused, not sliced without one.
        val none = PrimeTower(2, 20.0, List(2) { 45.0 }) { mapOf("enable_prime_tower" to "1", "layer_height" to "0.4", "prime_tower_line_width" to "0.05")[it]?.let { v -> Setting.One(v) } }
        assertFailsWith<IllegalArgumentException> { Placement.place(plate(256), none) }
    }

    @Test fun twoNozzlesNeedMoreRoomOnThinLayers() {
        fun behind(layer: Double, vararg nozzles: String) = PrimeTower(2, 20.0, List(2) { 30.0 }) { when (it) {
            "enable_prime_tower" -> Setting.One("1"); "layer_height" -> Setting.One("$layer"); "prime_tower_width" -> Setting.One("60")
            "nozzle_diameter" -> Setting.Many(nozzles.toList()); else -> null } }.behind
        for (layer in listOf(0.08, 0.12)) assertTrue(behind(layer, "0.4", "0.4") > behind(layer, "0.4") + 3, "$layer: ${behind(layer, "0.4", "0.4")}")
        near(behind(0.2, "0.4", "0.4"), behind(0.24, "0.4", "0.4"))
        near(behind(0.2, "0.4"), behind(0.12, "0.4"))
    }

    @Test fun swappedNozzlesNeedMoreRoomFromSevenFilaments() {
        fun behind(n: Int, nozzles: String) = PrimeTower(n, 20.0, List(n) { 30.0 }) { when (it) {
            "enable_prime_tower" -> Setting.One("1"); "nozzle_diameter" -> Setting.Many(listOf("0.4", "0.4"))
            "extruder_max_nozzle_count" -> Setting.Many(listOf("1", nozzles)); else -> null } }.behind
        for (n in listOf(7, 8, 16)) near(behind(n, "1") + 6, behind(n, "6"))
        near(behind(6, "1"), behind(6, "6"))
    }

    /** The comparison with the official build gives its plate of four filaments this place (cases.py, FOUR_FILAMENTS_ROOM). */
    @Test fun theComparisonsPlateHasTheAppsPlace() {
        // The width in the P1S's "0.20mm Standard @BBL X1C".
        val tower = PrimeTower(4, 20.0, List(4) { 30.0 }) { mapOf("enable_prime_tower" to "1", "prime_tower_width" to "35")[it]?.let { v -> Setting.One(v) } }
        assertEquals(15 to 256 - 44, Placement.place(plate(256), tower), "${tower.behind}")
    }

    @Test fun brimsAreFixedOrGrowWithTheHeight() {
        near(3.5, tower(100.0, smooth).before)                                                 // the engines' default is 3
        near(0.0, tower(100.0, smooth, "prime_tower_brim_width" to "0").before)
        near(4.5, tower(50.0, smooth, "prime_tower_brim_width" to "-1").before)
        near(8.5, tower(100.0, smooth, "prime_tower_brim_width" to "-1").before)
        near(8.5, tower(300.0, smooth, "prime_tower_brim_width" to "-1").before)
        near(3.5, tower(100.0, smooth, "prime_tower_brim_width" to "wide").before)
    }

    @Test fun aWiderNozzleDrawsWiderBrimLines() =
        near(4.0, PrimeTower(1, 100.0) { if (it == "nozzle_diameter") Setting.Many(listOf("0.4", "0.8")) else null }.before)

    @Test fun ribsAndRaftsAddRoom() {
        val plain = tower(200.0, smooth).behind
        near(plain + 20 / kotlin.math.sqrt(2.0), tower(200.0, smooth, "wipe_tower_extra_rib_length" to "20").behind)
        near(plain, tower(200.0, smooth, "wipe_tower_extra_rib_length" to "-20").behind)
        near(plain - 8 / kotlin.math.sqrt(2.0), tower(200.0, smooth, "prime_tower_rib_wall" to "0").behind)
        assertTrue(tower(200.0, smooth, "prime_tower_rib_width" to "300").behind in plain..plain + 20, "a rib is at most half the tower wide")
        assertTrue(tower(150.0, smooth, "raft_layers" to "20").behind >= tower(156.1, smooth).behind, "20 layers made the tower 6.1 mm taller")
        near(tower(200.0 + 21 * 0.32, smooth).behind, tower(200.0, smooth, "raft_layers" to "20").behind)
    }

    @Test fun theTowerMovesInFromEveryPrintersEdge() {
        val dual = "extruder_printable_area" to listOf("0x0,325x0,325x320,0x320", "25x0,350x0,350x320,25x320")
        for ((printer, name) in listOf(plate(256) to "256", plate(180) to "A1 mini", plate(340, 320) to "H2S", plate(330, 320) to "A2L", plate(350, 320, dual) to "H2D"))
            for (brim in listOf("3", "-1", "20")) for (height in listOf(20.0, 150.0, 180.0, 250.0, 325.0)) {
                val t = tower(height, smooth, "prime_tower_brim_width" to brim); val (x, y) = Placement.place(printer, t)!!
                val (left, back) = when (name) { "A1 mini" -> 0 to 180; "256" -> 0 to 256; "H2D" -> 25 to 320; else -> 0 to 320 }
                assertTrue(x - t.before >= left + 1 && y + t.behind <= back, "$name, brim $brim, $height mm: $x, $y")
            }
    }

    @Test fun lowPlatesKeepTheirPlace() {
        for (height in listOf(5.0, 20.0, 60.0, 100.0, 135.0)) assertEquals(15 to 220, Placement.place(plate(256), tower(height, smooth)), "$height")
        assertEquals(15 to 220, Placement.place(plate(256), tower(100.0, filaments = 2)))
        assertEquals(15 to 205, Placement.place(plate(256), tower(250.0, smooth)))
        assertEquals(22, Placement.place(plate(256), tower(150.0, smooth, "prime_tower_brim_width" to "20"))!!.first, "a wide brim moves it right")
    }

    @Test fun anUnknownHeightCountsAsThePrintersOwn() {
        assertEquals(tower(256.0, smooth).behind, tower(null, smooth, "printable_height" to "256").behind)
        assertEquals(tower(350.0, smooth).behind, tower(null, smooth).behind)
    }

    @Test fun aJobTakesTheUsersChangesOverItsPresets() {
        val library = PresetLibrary(ProfileSource { path -> when (path) {
            "profiles/BBL.json" -> """{"machine_list":[{"name":"M","sub_path":"m.json"}],"process_list":[{"name":"Q","sub_path":"q.json"}]}"""
            "profiles/BBL/m.json" -> """{"name":"M","type":"machine","printable_area":["0x0","256x0","256x256","0x256"],"printable_height":"250","nozzle_diameter":["0.4"]}"""
            "profiles/BBL/q.json" -> """{"name":"Q","type":"process","enable_prime_tower":"1","timelapse_type":"0","prime_tower_brim_width":"-1"}"""
            else -> null
        } })
        fun arguments(height: Double?, vararg changes: Pair<String, String>) =
            SliceJob(byteArrayOf(1), "M", "Q", listOf("F"), changes.associate { (k, v) -> k to Setting.One(v) }, plateHeight = height).arguments(library)
        assertTrue("--wipe-tower-y=220" in arguments(250.0))
        assertTrue("--wipe-tower-y=200" in arguments(250.0, "timelapse_type" to "1"))
        assertTrue("--wipe-tower-y=205" in arguments(250.0, "timelapse_type" to "1", "prime_tower_brim_width" to "3"))
        assertEquals(arguments(250.0, "timelapse_type" to "1"), arguments(null, "timelapse_type" to "1"))
    }
}
