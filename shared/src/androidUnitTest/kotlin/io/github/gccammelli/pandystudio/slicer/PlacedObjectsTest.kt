package io.github.gccammelli.pandystudio.slicer

import io.github.gccammelli.pandystudio.io.SceneObject
import io.github.gccammelli.pandystudio.io.ThreeMf
import io.github.gccammelli.pandystudio.io.Zip
import io.github.gccammelli.pandystudio.model.Mat4
import io.github.gccammelli.pandystudio.model.Mesh
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

class PlacedObjectsTest {
    private val mesh = Mesh(floatArrayOf(0f, 0f, 0f, 9f, 0f, 0f, 0f, 9f, 0f, 0f, 0f, 9f), intArrayOf(0, 2, 1, 0, 1, 3, 1, 2, 3, 0, 3, 2))
    private fun plate(vararg names: String) = ThreeMf.writePlain(names.map { SceneObject(it, mesh, Mat4.translation(50f, 50f, 0f)) })

    @Test fun countsEveryObjectOnThePlate() {
        assertEquals(1, PlacedObjects.read(plate("a")).count)
        assertEquals(3, PlacedObjects.read(plate("same", "same", "<item objectid=\"9\"/>")).count)
    }

    @Test fun saysWhetherObjectsBringTheirOwnLayers() {
        assertEquals(false, PlacedObjects.read(plate("a")).ownLayers)
        val model = "3D/3dmodel.model" to "<build><item /></build>".encodeToByteArray()
        assertEquals(true, PlacedObjects.read(Zip.write(listOf(model, "Metadata/layer_heights_profile.txt" to "object_id=1|0;0.2".encodeToByteArray()))).ownLayers)
        assertEquals(true, PlacedObjects.read(Zip.write(listOf(model, "Metadata/layer_config_ranges.xml" to "<objects/>".encodeToByteArray()))).ownLayers)
    }

    /** A model of one object made of the triangles in the plane at z 0 that start at each of [at], 4 mm wide, placed by [transform]. */
    private fun pieces(vararg at: Pair<Int, Int>, transform: String = "1 0 0 0 1 0 0 0 1 0 0 0", shared: Boolean = true): ByteArray {
        val vertices = at.joinToString("") { (x, y) -> listOf(x to y, x + 4 to y, x to y + 4, x + 4 to y + 4).joinToString("") { """<vertex x="${it.first}" y="${it.second}" z="0"/>""" } }
        val triangles = at.indices.joinToString("") { i ->
            val v = i * 4
            """<triangle v1="$v" v2="${v + 1}" v3="${v + 2}"/><triangle v1="${v + if (shared) 1 else 0}" v2="${v + 3}" v3="${v + 2}"/>"""
        }
        return Zip.write(listOf("3D/3dmodel.model" to """<model unit="millimeter"><resources><object id="1"><mesh><vertices>$vertices</vertices><triangles>$triangles</triangles></mesh></object></resources><build><item objectid="1" transform="$transform"/></build></model>""".encodeToByteArray()))
    }

    @Test fun findsAPieceInsideABoxWhenTheObjectReachesOutOfIt() {
        val box = Placement.Box(10.0, 210.0, 40.0, 240.0)
        assertEquals(true, PlacedObjects.pieceWithin(pieces(20 to 220, 120 to 120), box), "one piece in, one far off")
        assertEquals(false, PlacedObjects.pieceWithin(pieces(38 to 220, 120 to 120), box), "a piece that only reaches in")
        assertEquals(false, PlacedObjects.pieceWithin(pieces(120 to 120), box))
        assertEquals(true, PlacedObjects.pieceWithin(pieces(0 to 0, 100 to 0, transform = "1 0 0 0 1 0 0 0 1 20 220 0"), box), "where the item puts it")
        assertEquals(false, PlacedObjects.pieceWithin(pieces(20 to 220, transform = "1 0 0 0 1 0 0 0 1 100 0 0"), box))
        assertEquals(false, PlacedObjects.pieceWithin("not a model".encodeToByteArray(), box))
    }

    @Test fun readsTheEditorsOwnFiles() {
        assertEquals(true, PlacedObjects.pieceWithin(plate("a"), Placement.Box(0.0, 0.0, 200.0, 200.0)))
        assertEquals(false, PlacedObjects.pieceWithin(plate("a"), Placement.Box(100.0, 100.0, 200.0, 200.0)))
    }

    @Test fun trianglesThatMeetWithoutSharingVerticesAreOnePiece() {
        // Two halves of a square, each with vertices of its own at the same spots: inside the box as one only if both are.
        val square = """<vertex x="38" y="220" z="0"/><vertex x="42" y="220" z="0"/><vertex x="38" y="224" z="0"/><vertex x="38" y="224" z="0"/><vertex x="34" y="220" z="0"/><vertex x="38" y="220" z="0"/>"""
        val model = Zip.write(listOf("3D/3dmodel.model" to """<model unit="millimeter"><resources><object id="1"><mesh><vertices>$square</vertices><triangles><triangle v1="0" v2="1" v3="2"/><triangle v1="3" v2="4" v3="5"/></triangles></mesh></object></resources><build><item objectid="1"/></build></model>""".encodeToByteArray()))
        assertEquals(false, PlacedObjects.pieceWithin(model, Placement.Box(10.0, 210.0, 40.0, 240.0)))
    }

    @Test fun countsTagsAcrossReadBufferEdges() {
        // One tag starting at each offset round the 64 KiB buffer's end.
        for (pad in (1 shl 16) - 8..(1 shl 16) + 2)
            assertEquals(2, PlacedObjects.read(Zip.write(listOf("3D/3dmodel.model" to ("x".repeat(pad) + "<item a/><<item b/>").encodeToByteArray()))).count, "$pad")
    }

    @Test fun aFileWithoutAPlateIsRefused() {
        assertFailsWith<IllegalArgumentException> { PlacedObjects.read(Zip.write(listOf("other" to byteArrayOf(1)))) }
        assertFailsWith<IllegalArgumentException> { PlacedObjects.read(Zip.write(listOf("3D/3dmodel.model" to "<build/>".encodeToByteArray()))) }
    }

    private fun assertHeight(expected: Double?, file: ByteArray, what: String = "") {
        val height = PlacedObjects.read(file).height
        if (expected == null) assertEquals(null, height, what) else assertEquals(expected, height ?: -1.0, 1e-4, what)
    }
    private fun box(x: Float, y: Float, z: Float) = Mesh(floatArrayOf(0f, 0f, 0f, x, 0f, 0f, 0f, y, 0f, 0f, 0f, z, x, y, z), intArrayOf(0, 2, 1, 0, 1, 3, 1, 2, 3, 0, 3, 2))
    private fun placed(mesh: Mesh, transform: Mat4) = SceneObject("a", mesh, transform)
    private fun plate(vararg objects: SceneObject) = ThreeMf.writePlain(objects.toList())
    private val up = Mat4.translation(50f, 50f, 0f)

    @Test fun thePlateIsAsHighAsItsHighestObject() {
        assertHeight(9.0, plate("a"))
        assertHeight(200.0, plate(placed(box(10f, 10f, 30f), up), placed(box(10f, 10f, 200f), up), placed(box(10f, 10f, 31f), up)))
        assertHeight(45.0, plate(placed(box(10f, 10f, 30f), Mat4.translation(50f, 50f, 15f))), "raised")
        assertHeight(30.0, plate(placed(box(10f, 10f, 30f), Mat4.translation(50f, 50f, -10f))), "partly below the bed: the engines count all of it")
    }

    @Test fun turnedScaledAndMirroredObjects() {
        val mesh = box(20f, 40f, 100f)
        assertHeight(40.0, plate(placed(mesh, up * Mat4.rotationX(90f))), "on its front")
        assertHeight(40.0, plate(placed(mesh, Mat4.translation(50f, 50f, 40f) * Mat4.rotationX(-90f))), "on its back")
        assertHeight(20.0, plate(placed(mesh, Mat4.translation(0f, 0f, 20f) * Mat4.rotationY(90f))), "on its side")
        assertHeight(100.0, plate(placed(mesh, up * Mat4.rotationZ(33f))), "turned on the bed")
        assertHeight(250.0, plate(placed(mesh, up * Mat4.scale(1f, 1f, 2.5f))))
        assertHeight(100.0, plate(placed(mesh, Mat4.translation(0f, 0f, 100f) * Mat4.scale(1f, 1f, -1f))), "mirrored")
    }

    private fun model(body: String, unit: String = "millimeter") = """<?xml version="1.0"?><!-- <vertex z="999"/> --><model unit="$unit" xmlns:p="x">$body</model>""".encodeToByteArray()
    private fun mesh(id: Int, z: Int) = """<object id="$id" name="a &gt; b"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex  z = '$z'  y="5" x="5.0"/></vertices><triangles><triangle v1="0" v2="1" v3="1"/></triangles></mesh></object>"""
    private fun file(vararg entries: Pair<String, ByteArray>) = Zip.write(entries.toList())

    @Test fun componentsInsideComponents() {
        val nested = mesh(1, 10) + """<object id="2"><components><component objectid="1"/><component objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 40"/></components></object>""" +
            """<object id="3"><components><component objectid="2" transform="1 0 0 0 1 0 0 0 2 0 0 5"/></components></object>"""
        assertHeight(105.0, file("3D/3dmodel.model" to model("<resources>$nested</resources><build><item objectid=\"3\" transform=\"1 0 0 0 1 0 0 0 1 9 9 0\"/></build>")))
        // A part in a file of its own, with its own unit, that comes before or after the plate's.
        val part = "3D/Objects/part.model" to model("<resources>${mesh(1, 2)}</resources>", "centimeter")
        val root = "3D/3dmodel.model" to model("""<resources><object id="1"><components><component p:path="/3D/Objects/part.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 1"/></components></object></resources><build><item objectid="1"/></build>""")
        assertHeight(21.0, file(part, root)); assertHeight(21.0, file(root, part))
    }

    @Test fun unitsAndNumbersInEveryNotation() {
        fun one(z: String, unit: String = "millimeter") = file("3D/3dmodel.model" to model("""<resources><object id="1"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="1" z="$z"/></vertices></mesh></object></resources><build><item objectid="1"/></build>""", unit))
        for ((text, value) in mapOf("12.5" to 12.5, "1.25e1" to 12.5, "+12.5" to 12.5, "12.500000000000000001" to 12.5, ".5" to 0.5, "7" to 7.0)) assertHeight(value, one(text), text)
        assertHeight(50.8, one("2", "inch")); assertHeight(2.0, one("2000", "micron"))
    }

    @Test fun aHeightThatCannotBeReadIsUnknownAndTheObjectsAreStillCounted() {
        val item = "<build><item objectid=\"1\"/></build>"
        for ((what, body) in mapOf("no such object" to item, "a wrong number" to mesh(1, 5).replace("z=\"0\"", "z=\"zero\"") + item, "no z" to mesh(1, 5).replace("z=\"0\"", "") + item,
            "no height" to mesh(1, 0) + item, "a circle" to """<object id="1"><components><component objectid="1"/></components></object>""" + item,
            "a short transform" to mesh(1, 5) + "<build><item objectid=\"1\" transform=\"1 0 0\"/></build>", "not a number" to mesh(1, 5).replace("z=\"0\"", "z=\"NaN\"") + item)) {
            val read = PlacedObjects.read(file("3D/3dmodel.model" to model(body)))
            assertEquals(1, read.count, what); assertEquals(null, read.height, what)
        }
        assertEquals(null, PlacedObjects.read(file("3D/3dmodel.model" to model(mesh(1, 5) + item, "parsec"))).height)
        assertEquals(PlacedObjects(1, null), PlacedObjects.read(file("3D/3dmodel.model" to model(mesh(1, 5) + "<build><item objectid=\"1").let { it.copyOf(it.size - "</model>".length) })), "broken off")
    }

    @Test fun tagsAcrossReadBufferEdges() {
        for (pad in (1 shl 16) - 330..(1 shl 16) - 40 step 7)
            assertHeight(50.0, file("3D/3dmodel.model" to model(" ".repeat(pad) + mesh(1, 50) + "<build><item objectid=\"1\"/></build>")), "$pad")
    }

    @Test fun damageAfterThePlatesModelOnlyHidesTheHeight() {
        val model = "3D/3dmodel.model" to model(mesh(1, 50) + "<build><item objectid=\"1\"/></build>")
        val other = ByteArray(4000) { (it * 31 % 251).toByte() }
        val good = file(model, "Metadata/other.model" to other, "Metadata/x.bin" to other)
        fun find(name: String) = good.toString(Charsets.ISO_8859_1).indexOf(name)
        assertEquals(1, PlacedObjects.read(good).count)
        // Cut off in each of the entries behind the model, and one of them damaged.
        for (cut in listOf(find("Metadata/other.model") + 100, find("Metadata/x.bin") + 100)) assertEquals(PlacedObjects(1, null), PlacedObjects.read(good.copyOf(cut)), "$cut")
        for (name in listOf("Metadata/other.model", "Metadata/x.bin")) {
            val damaged = good.copyOf(); for (i in 0..40) damaged[find(name) + name.length + 20 + i] = -1
            assertEquals(PlacedObjects(1, null), PlacedObjects.read(damaged), name)
        }
    }

    @Test fun damageInOrBeforeThePlatesModelFails() {
        val plate = "3D/3dmodel.model" to model(mesh(1, 50) + "<build><item objectid=\"1\"/></build>")
        val part = "3D/Objects/part.model" to model("<resources>${mesh(1, 2)}</resources>")
        for ((name, file) in listOf("3D/3dmodel.model" to file(plate), "3D/Objects/part.model" to file(part, plate))) {
            val at = file.toString(Charsets.ISO_8859_1).indexOf(name) + name.length
            assertFailsWith<java.io.IOException>("cut off in $name") { PlacedObjects.read(file.copyOf(at + 60)) }
            val damaged = file.copyOf(); for (i in 0..40) damaged[at + 20 + i] = -1
            assertFailsWith<java.io.IOException>("damaged $name") { PlacedObjects.read(damaged) }
            // The checksum stands behind the data, so it is only known when everything has been read.
            val checksum = file.copyOf(); val behind = file.toString(Charsets.ISO_8859_1).indexOf("PK\u0007\u0008", at)
            assertTrue(behind > 0); checksum[behind + 4] = (checksum[behind + 4] + 1).toByte()
            assertFailsWith<java.io.IOException>("checksum of $name") { PlacedObjects.read(checksum) }
        }
    }
}
