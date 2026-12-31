package io.github.gccammelli.pandystudio.slicer

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

class TowerLinesTest {
    private val start = "M83\n; FEATURE: Custom\nG1 X0 Y230 E0\nG1 X100 E5\n"
    /** A layer of tower lines across 20 to 30 mm, then [rest]. */
    private fun layer(rest: String) = "; CHANGE_LAYER\n; FEATURE: Prime tower\nG1 X20 Y230\nG1 X30 E1\n$rest"
    private fun collides(vararg layers: String) = TowerLines.collides((start + layers.joinToString("\n")).lineSequence())
    private fun wall(from: Int, to: Int, y: Int = 230) = "; FEATURE: Outer wall\nG1 X$from Y$y\nG1 X$to E1\n"

    @Test fun aLineWhereTheTowerPrintsOnTheSameLayerCollides() {
        assertEquals(true, collides(layer(wall(22, 28))))
        assertEquals(false, collides(layer(wall(50, 60))))
        assertEquals(false, collides(layer(wall(22, 28, y = 232))), "beside the line")
        assertEquals(false, collides(layer(""), "; CHANGE_LAYER\n" + wall(22, 28)), "above the tower's top, or under a layer without it")
        assertEquals(true, collides("; CHANGE_LAYER\n" + wall(22, 28) + "; FEATURE: Prime tower\nG1 X20 Y230\nG1 X30 E1"), "in either order")
    }

    @Test fun aTouchIsNotACollision() {
        assertEquals(false, collides(layer("; FEATURE: Outer wall\nG1 X29.3 Y230\nG1 X40 E1")), "three squares")
        assertEquals(true, collides(layer(wall(28, 40))))
    }

    @Test fun onlyPrintedLinesOfObjectsCount() {
        assertEquals(false, collides(layer("; FEATURE: Outer wall\nG1 X22 Y230\nG1 X28\nG0 X22 E1\nG1 E2\nG1 X28 E-0.8")), "travel, wipe and flush")
        for (other in listOf("Custom", "Skirt")) assertEquals(false, collides(layer("; FEATURE: $other\nG1 X22 Y230\nG1 X28 E1")), other)
        assertEquals(true, collides(layer("; FEATURE: Support\nG1 X22 Y230\nG1 X28 E1")))
        assertEquals(false, collides(layer("; WIPE_TOWER_START\n; FEATURE: Outer wall\nG1 X22 Y230\nG1 X28 E1\n; WIPE_TOWER_END")), "the tower's own")
    }

    @Test fun readsArcsAndAbsoluteNumbers() {
        // Half a circle from 22 to 28 mm that dips to y 230 in the middle, and one that bends away.
        assertEquals(false, collides(layer("; FEATURE: Outer wall\nG1 X22 Y233\nG2 X28 Y233 I3 J0 E1")))
        assertEquals(true, collides(layer("; FEATURE: Outer wall\nG1 X22 Y233\nG3 X28 Y233 I3 J0 E1")))
        assertEquals(true, collides(layer("M82\nG92 E0\n; FEATURE: Outer wall\nG1 X22 Y230\nG1 X28 E1")))
        assertEquals(false, collides(layer("M82\nG92 E5\n; FEATURE: Outer wall\nG1 X22 Y230\nG1 X28 E4")))
        assertEquals(true, collides(layer("G91\n; FEATURE: Outer wall\nG1 X-8\nG1 X6 E1\nG90")))
    }

    /** Lines as Bambu Studio 02.09.02.65 and OrcaSlicer 2.5.5 wrote them, shortened; both mark a tower the same way. */
    @Test fun readsTheEnginesOwnTower() {
        val printed = """
            ; CHANGE_LAYER
            ; Z_HEIGHT: 0.4
            ; LAYER_HEIGHT: 0.2
            G1  Y235.299   F5400
            ; FEATURE: Prime tower
            ; LINE_WIDTH: 0.500000
            ; WIPE_TOWER_START
            M204 S10000
            G1  X17.010 Y236.299  
            G3  X15.076 Y233.989   I3.844 J-5.182 E0.1156
            G3  X16.252 Y231.371   I2.922 J-0.261 E0.1140
            G2  X15.694 Y224.324   I-5.282 J-3.127 E0.2863
            ; WIPE_TOWER_END
        """.trimIndent()
        assertEquals(false, collides(printed, wall(50, 60)))
        assertEquals(true, collides(printed, "; FEATURE: Outer wall\nG1 X17.010 Y236.299\nG3 X15.076 Y233.989 I3.844 J-5.182 E0.1"))
    }

    @Test fun aPlateThatCantBeComparedIsRefused() {
        val json = "Metadata/plate_1.json" to """{"bbox_objects":[{"id":1000,"name":"wipe_tower","bbox":[20,225,30,235]}]}""".encodeToByteArray()
        fun files(gcode: String) = mapOf(json, "Metadata/plate_1.gcode" to gcode.encodeToByteArray())
        fun refusal(files: Map<String, ByteArray>) = assertFailsWith<IllegalStateException> { TowerLines.check(files) }.message!!
        assertEquals(null, collides("; CHANGE_LAYER\n" + wall(22, 28)))
        assertTrue(refusal(mapOf(json)).startsWith("Pandy couldn't check"))
        assertTrue(refusal(files(start)).startsWith("Pandy couldn't check"), "a tower is listed and no line of it found")
        assertEquals("An object prints where the prime tower does: X 20 to 30 mm, Y 225 to 235 mm. Move it away from there and slice again.",
            refusal(files(start + layer(wall(22, 28)))))
        TowerLines.check(files(start + layer(wall(50, 60))))
        TowerLines.check(mapOf("Metadata/plate_1.json" to """{"bbox_objects":[]}""".encodeToByteArray()))
        for (broken in listOf("not JSON", "{}", """{"bbox_objects":[{"id":1000,"name":"wipe_tower","bbox":[20,225]}]}"""))
            assertTrue(refusal(files(start) + ("Metadata/plate_1.json" to broken.encodeToByteArray())).startsWith("Pandy couldn't check"), broken)
        fun area(back: Int) = "Metadata/project_settings.config" to """{"printable_area":["0x0","256x0","256x$back","0x$back"]}""".encodeToByteArray()
        TowerLines.check(files(start + layer(wall(50, 60))) + area(256))
        fun sparse(value: String) = "Metadata/project_settings.config" to """{"wipe_tower_no_sparse_layers":"$value"}""".encodeToByteArray()
        TowerLines.check(files(start + layer(wall(50, 60))) + sparse("0"))
        assertTrue(refusal(files(start + layer(wall(50, 60))) + sparse("1")).contains("No sparse layers"))
        assertTrue(refusal(files(start + layer(wall(50, 60))) + area(234)).startsWith("The prime tower reaches past the edge"))
        // A project's plates are compared one by one: one without a tower needs no tower lines, and each with one is checked.
        val bare = "Metadata/plate_2.json" to """{"bbox_objects":[]}""".encodeToByteArray()
        TowerLines.check(files(start + layer(wall(50, 60))) + mapOf(bare, "Metadata/plate_2.gcode" to start.encodeToByteArray()))
        val second = "Metadata/plate_2.json" to json.second
        assertTrue(refusal(files(start + layer(wall(50, 60))) + mapOf(second, "Metadata/plate_2.gcode" to (start + layer(wall(22, 28))).encodeToByteArray()))
            .startsWith("An object prints"))
    }
}
