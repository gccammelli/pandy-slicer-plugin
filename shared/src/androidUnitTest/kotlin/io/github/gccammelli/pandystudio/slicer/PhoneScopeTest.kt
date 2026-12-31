package io.github.gccammelli.pandystudio.slicer

import io.github.gccammelli.pandystudio.io.Zip
import kotlin.test.*

class PhoneScopeTest {
    private fun model(xml: String, extra: List<Pair<String, ByteArray>> = emptyList()) = Zip.write(listOf("Metadata/model_settings.config" to xml.encodeToByteArray()) + extra, true)

    @Test fun allowsUnrelatedMetadataAndRejectsConflictingObjectSettings() {
        PhoneScope.check(model("""<config><object><metadata key="other" value="2"/></object></config>"""), mapOf("wall_loops" to "3"))
        val conflict = model("""<config><object><metadata key="wall_&#108;oops" value="2"/></object></config>""")
        assertFailsWith<IllegalArgumentException> { PhoneScope.check(conflict, mapOf("wall_loops" to "3")) }
        val blocked = model("""<config><object><metadata key="post_process" value="script"/></object></config>""")
        assertFailsWith<IllegalArgumentException> { PhoneScope.check(blocked, emptyMap()) }
    }

    @Test fun anEditorPlateIsOnePlateWithoutProjectSettingsOrBlockedOnes() {
        val plate = """<plate><metadata key="plater_id" value="1"/></plate>"""
        val own = """<object><metadata key="extruder" value="2"/></object>"""
        PhoneScope.checkEditor(model("<config>$own$plate</config>"))
        PhoneScope.checkEditor(Zip.write(listOf("3D/3dmodel.model" to "<model/>".encodeToByteArray()), true))
        for (refused in listOf(model("<config>$plate$plate</config>"),
            model("""<config><object><metadata key="post_process" value="script"/></object></config>"""),
            model("<config/>", listOf("Metadata/Project_Settings.config" to "{}".encodeToByteArray())),
            model("<config/>", listOf("metadata/model_settings.config" to "<config/>".encodeToByteArray()))))
            assertFailsWith<IllegalArgumentException> { PhoneScope.checkEditor(refused) }
        PhoneScope.check(model("<config>$plate$plate</config>"), emptyMap())   // a project as it is may have several
    }

    @Test fun filesThatArentCheckedAreOnlyListed() {
        for (deflate in listOf(true, false)) {
            val read = Zip.read(Zip.write(listOf("3D/3dmodel.model" to ByteArray(100) { 1 }, "kept" to byteArrayOf(2)), deflate)) { it == "kept" }
            assertEquals(listOf("3D/3dmodel.model" to 0, "kept" to 1), read.map { it.key to it.value.size })
        }
    }

    @Test fun refusesMalformedXmlAndExternalEntities() {
        assertFailsWith<IllegalArgumentException> { PhoneScope.check(model("<config><object>"), emptyMap()) }
        assertFailsWith<IllegalArgumentException> { PhoneScope.check(model("""<!DOCTYPE config [<!ENTITY e SYSTEM "file:///etc/passwd">]><config>&e;</config>"""), emptyMap()) }
        val invalid = Zip.write(listOf("Metadata/model_settings.config" to byteArrayOf(0xff.toByte(), 0xfe.toByte(), 0)), true)
        assertFailsWith<IllegalArgumentException> { PhoneScope.check(invalid, emptyMap()) }
    }
}
