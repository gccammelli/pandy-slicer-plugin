package io.github.gccammelli.pandystudio.slicer

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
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
        assertEquals(15 to 220, Placement.tower(x1))
        assertEquals(15 to 144, Placement.tower(printer(square(180))), "A1 mini")
        assertEquals(15 to 284, Placement.tower(printer(square(330, 320))), "A2L")
        assertEquals(40 to 284, Placement.tower(printer(square(350, 320),
            "extruder_printable_area" to listOf("0x0,325x0,325x320,0x320", "25x0,350x0,350x320,25x320"))), "H2D")
        assertEquals(36 to 220, Placement.tower(printer(square(256),
            "extruder_printable_area" to listOf("0x0,256x0,256x256,0x256", "20.5x0,256x0,256x256,20.5x256"))), "X2D")
    }

    @Test fun aPlateThatCannotBeReadGivesNoTowerPlace() {
        for (bad in listOf(emptyList(), listOf("0x0", "256x0"), listOf("0x0", "256x", "256x256"), listOf("0x0", "a", "256x256"), listOf("0x0", "1x2x3", "256x256")))
            assertNull(Placement.tower(printer("printable_area" to bad)), "$bad")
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

    @Test fun overlappingObjectsAreExplainedWithoutATowerTheUserCannotMove() {
        val conflict = SliceOutcome(-101, "G-code conflicts detected after slicing. … try moving the wipe tower …")
        val message = Placement.refusal(conflict, printer(square(180)))!!
        assertTrue("overlap" in message && "X 15 mm, Y 144 mm" in message, message)
        assertTrue("prime tower" !in Placement.refusal(conflict, null)!!)
        assertNull(Placement.refusal(SliceOutcome(-52, "Some objects are located over the boundary of the heated bed."), x1))
        assertNull(Placement.refusal(null, x1))
    }

    @Test fun anObjectInABlockedAreaIsExplained() {
        val message = Placement.refusal(SliceOutcome(-64, "Object conflicts were detected. Please verify the slicing of all plates in Bambu Studio before uploading."), x1)!!
        assertTrue("has to stay free" in message && "Bambu Studio" !in message, message)
    }
}
