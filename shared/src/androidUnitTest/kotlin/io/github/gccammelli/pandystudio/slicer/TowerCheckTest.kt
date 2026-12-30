package io.github.gccammelli.pandystudio.slicer

import io.github.gccammelli.pandystudio.io.Zip
import java.io.File
import kotlin.test.*

class TowerCheckTest {
    private val list = """{"bbox_objects":[{"id":1000,"name":"wipe_tower","bbox":[20,225,30,235]}]}"""
    private fun check(object_: String) {
        val file = File.createTempFile("sliced", ".3mf")
        try {
            file.writeBytes(Zip.write(listOf("Metadata/plate_1.json" to list,
                "Metadata/plate_1.gcode" to "M83\n; CHANGE_LAYER\n; FEATURE: Prime tower\nG1 X20 Y230\nG1 X30 E1\n$object_",
                "3D/3dmodel.model" to "not read").map { it.first to it.second.encodeToByteArray() }, true))
            TowerLines.checkFile(file)
        } finally { file.delete() }
    }

    @Test fun aSlicedFileIsCheckedFromTheDisk() {
        check("; FEATURE: Outer wall\nG1 X50 Y230\nG1 X60 E1\n")
        assertFailsWith<IllegalStateException> { check("; FEATURE: Outer wall\nG1 X22 Y230\nG1 X28 E1\n") }
    }
}
