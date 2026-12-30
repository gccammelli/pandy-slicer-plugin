package io.github.gccammelli.pandystudio.slicer

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** An editor plate is sliced as the user laid it out, on both engines. */
class PlacementTest {
    private fun printer(vararg values: Pair<String, List<String>>) = Preset("P", "machine", values.associate { (k, v) -> k to Setting.Many(v) })
    private fun square(x: Int, y: Int = x) = "printable_area" to listOf("0x0", "${x}x0", "${x}x$y", "0x$y")
    private val x1 = printer(square(256))

    @Test fun nothingIsRearranged() {
        assertEquals(listOf("--arrange", "0", "--wipe-tower-x=15", "--wipe-tower-y=220"), Placement.arguments(x1))
        assertEquals(listOf("--arrange", "0"), Placement.arguments(null))
    }

    @Test fun theTowerStaysOnThePlateWhereEveryNozzleReaches() {
        assertEquals(15 to 220, Placement.place(x1))
        assertEquals(15 to 144, Placement.place(printer(square(180))), "A1 mini")
        assertEquals(15 to 284, Placement.place(printer(square(330, 320))), "A2L")
        assertEquals(40 to 284, Placement.place(printer(square(350, 320),
            "extruder_printable_area" to listOf("0x0,325x0,325x320,0x320", "25x0,350x0,350x320,25x320"))), "H2D")
        assertEquals(36 to 220, Placement.place(printer(square(256),
            "extruder_printable_area" to listOf("0x0,256x0,256x256,0x256", "20.5x0,256x0,256x256,20.5x256"))), "X2D")
    }

    @Test fun aPlateThatCannotBeReadGivesNoTowerPlace() {
        for (bad in listOf(emptyList(), listOf("0x0", "256x0"), listOf("0x0", "256x", "256x256"), listOf("0x0", "a", "256x256"), listOf("0x0", "1x2x3", "256x256")))
            assertNull(Placement.place(printer("printable_area" to bad)), "$bad")
    }

    private fun sliced(vararg objects: String) = mapOf("Metadata/plate_1.json" to """{"bbox_objects":[${objects.joinToString()}]}""".encodeToByteArray(),
        "Metadata/plate_1.gcode" to ByteArray(0))
    private val cube = """{"id":37,"name":"cube","bbox":[50,50,70,70]}"""
    private val tower = """{"id":1000,"name":"wipe_tower","bbox":[12,217,25,230]}"""

    @Test fun anObjectTheEngineLeftOutFailsTheSlice() {
        Placement.check(1, sliced(cube))
        Placement.check(2, sliced(cube, cube, tower))
        Placement.check(1, sliced("""{"id":40,"name":"wipe_tower"}"""))
        assertTrue("An object is off the plate" in assertFailsWith<IllegalStateException> { Placement.check(2, sliced(cube)) }.message!!)
        assertTrue("An object is off the plate" in assertFailsWith<IllegalStateException> { Placement.check(2, sliced(cube, tower)) }.message!!)
        assertTrue("2 objects are off the plate" in assertFailsWith<IllegalStateException> { Placement.check(3, sliced(cube)) }.message!!)
        assertFailsWith<IllegalStateException> { Placement.check(1, sliced(cube, cube)) }
    }

    @Test fun aSlicedFileThatDoesNotListItsObjectsFails() {
        assertFailsWith<IllegalStateException> { Placement.check(1, emptyMap()) }
        for (bad in listOf("", "{}", """{"bbox_objects":3}""", "[]"))
            assertFailsWith<IllegalStateException>(bad) { Placement.check(1, mapOf("Metadata/plate_1.json" to bad.encodeToByteArray())) }
    }

    private val printed = PrimeTower(1, 200.0) { if (it == "timelapse_type" || it == "enable_prime_tower") Setting.One("1") else null }
    private val none = PrimeTower(1, 200.0) { null }
    private fun refusal(code: Int, tower: PrimeTower? = printed, towerRefused: Boolean = false) =
        Placement.refusal(SliceOutcome(code, "The engine's own words, with Bambu Studio in them."), 15 to 131, tower, towerRefused)

    @Test fun overlappingObjectsAreExplainedWithTheTowersOwnPlace() {
        val message = refusal(-101)!!
        assertTrue("overlap" in message && "X 15 mm, Y 131 mm" in message, message)
        assertTrue("prime tower" !in refusal(-101, none)!!)
        assertTrue("prime tower" !in Placement.refusal(SliceOutcome(-101, ""), null, printed, false)!!)
        assertNull(refusal(-52))
        assertNull(Placement.refusal(null, 15 to 220, printed, true))
    }

    @Test fun anObjectInABlockedAreaIsExplained() {
        val message = refusal(-64)!!
        assertTrue("has to stay free" in message && "Bambu Studio" !in message, message)
    }

    @Test fun aTowerThatDoesNotFitIsNamed() {
        for (code in listOf(-64, -100)) {
            val message = refusal(code, towerRefused = true)!!
            assertTrue("prime tower doesn't fit" in message && "Move" !in message, message)
        }
        assertNull(refusal(-100), "slicing also fails for many other reasons")
    }

    @Test fun somethingOffThePlateNamesTheTowerOnlyWhenThereIsOne() {
        assertTrue(refusal(-104)!!.let { "prime tower" in it && "brim or supports of an object" in it && "as tall as the printer allows" in it })
        assertTrue(refusal(-104, none)!!.let { "prime tower" !in it && "brim or supports of an object" in it })
    }

    @Test fun theReasonFitsTheTower() {
        fun reason(filaments: Int, vararg settings: Pair<String, String>, code: Int = -64) =
            refusal(code, PrimeTower(filaments, 60.0) { (mapOf("enable_prime_tower" to "1") + settings)[it]?.let { v -> Setting.One(v) } }, towerRefused = true)!!
        assertTrue(reason(2).let { "prime volume" in it && "timelapse" !in it })
        assertTrue(reason(1, "timelapse_type" to "1").let { "prime volume" !in it && "timelapse" in it })
        for (filaments in 1..2) assertTrue(reason(filaments, "timelapse_type" to "1", "wipe_tower_rotation_angle" to "45").let { "rotation angle to 0" in it && "taller" !in it })
        assertTrue("rotation" !in reason(2, "wipe_tower_rotation_angle" to "0"))
        // Bambu Studio only says that something is outside.
        assertTrue("prime volume" in reason(2, code = -104) && "prime volume" !in reason(1, "timelapse_type" to "1", code = -104))
        assertTrue("rotation angle to 0" in reason(2, "wipe_tower_rotation_angle" to "45", code = -104))
    }

    /** Lines of refused and of sliced plates, as the engines wrote them. */
    @Test fun onlyTheEnginesRefusalsOfTheTowerCount() {
        val log = "[2026-12-27 16:09:54.372987] [0x00007e071aeda840] [error]   [BambuStudio.cpp:8031 run] "
        for ((kind, line) in listOf(
            EngineKind.ORCA to "Prime tower is partially outside the printable area, and it cannot be printed.",
            EngineKind.ORCA to "Prime tower is too close to an exclusion area, and collisions will be caused.",
            EngineKind.ORCA to "Prime tower is too close to the clumping detection area, and collisions will be caused.",
            EngineKind.BAMBU to log + "got error when validate: Prime Tower is too close to exclusion area, and collisions will be caused.",
            EngineKind.BAMBU to log + "got error when validate: Prime Tower is too close to clumping detection area, and collisions will be caused."))
            assertTrue(Placement.refusesTower(kind, line), line)
        for ((kind, line) in listOf(
            EngineKind.ORCA to "[warning] got warnings: Prime tower is partially outside the printable area, and it cannot be printed.",
            EngineKind.ORCA to "Prime tower is too close to others, and collisions may be caused.",
            EngineKind.ORCA to "Prime tower is too close to an exclusion area. There may be collisions when printing.",
            EngineKind.ORCA to "cube is too close to exclusion area, and collisions will be caused.",
            EngineKind.BAMBU to log + "got warnings: Prime Tower is too close to others, and collisions may be caused.",
            EngineKind.BAMBU to log + "got error when validate: cube is too close to exclusion area, and collisions will be caused.",
            EngineKind.BAMBU to "Prime Tower is too close to exclusion area, and collisions will be caused."))
            assertFalse(Placement.refusesTower(kind, line), line)
    }

    @Test fun anObjectWhollyInsideTheTowerIsRefused() {
        fun plate(vararg objects: String) = mapOf("Metadata/plate_1.json" to """{"bbox_objects":[${objects.joinToString(",")}]}""".encodeToByteArray())
        fun thing(left: Int, front: Int, right: Int, back: Int) = """{"id":41,"name":"","bbox":[$left,$front,$right,$back]}"""
        val tower = """{"id":1000,"name":"wipe_tower","bbox":[11.8,216.8,39.2,243.6]}"""
        val box = Placement.Box(11.8, 216.8, 39.2, 243.6)
        assertNull(Placement.checkTower(plate(thing(22, 227, 28, 233))), "no tower, nothing to stand in")
        assertEquals(box, Placement.checkTower(plate(thing(111, 118, 131, 138), tower)))
        assertEquals(box, Placement.checkTower(plate(thing(30, 227, 50, 233), tower)), "boxes that only overlap: ribs reach far")
        assertEquals("An object stands where the prime tower prints: X 12 to 39 mm, Y 217 to 244 mm. Move it away from there and slice again.",
            assertFailsWith<IllegalStateException> { Placement.checkTower(plate(thing(111, 118, 131, 138), thing(22, 227, 28, 233), tower)) }.message)
    }
}
