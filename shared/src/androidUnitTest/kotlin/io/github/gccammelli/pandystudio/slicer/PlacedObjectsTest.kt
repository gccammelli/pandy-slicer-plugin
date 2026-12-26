package io.github.gccammelli.pandystudio.slicer

import io.github.gccammelli.pandystudio.io.SceneObject
import io.github.gccammelli.pandystudio.io.ThreeMf
import io.github.gccammelli.pandystudio.io.Zip
import io.github.gccammelli.pandystudio.model.Mat4
import io.github.gccammelli.pandystudio.model.Mesh
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith

class PlacedObjectsTest {
    private val mesh = Mesh(floatArrayOf(0f, 0f, 0f, 9f, 0f, 0f, 0f, 9f, 0f, 0f, 0f, 9f), intArrayOf(0, 2, 1, 0, 1, 3, 1, 2, 3, 0, 3, 2))
    private fun plate(vararg names: String) = ThreeMf.writePlain(names.map { SceneObject(it, mesh, Mat4.translation(50f, 50f, 0f)) })

    @Test fun countsEveryObjectOnThePlate() {
        assertEquals(1, PlacedObjects.count(plate("a")))
        assertEquals(3, PlacedObjects.count(plate("same", "same", "<item objectid=\"9\"/>")))
    }

    @Test fun countsTagsAcrossReadBufferEdges() {
        // One tag starting at each offset round the 64 KiB buffer's end.
        for (pad in (1 shl 16) - 8..(1 shl 16) + 2)
            assertEquals(2, PlacedObjects.count(Zip.write(listOf("3D/3dmodel.model" to ("x".repeat(pad) + "<item a/><<item b/>").encodeToByteArray()))), "$pad")
    }

    @Test fun aFileWithoutAPlateIsRefused() {
        assertFailsWith<IllegalArgumentException> { PlacedObjects.count(Zip.write(listOf("other" to byteArrayOf(1)))) }
        assertFailsWith<IllegalArgumentException> { PlacedObjects.count(Zip.write(listOf("3D/3dmodel.model" to "<build/>".encodeToByteArray()))) }
    }
}
