package io.github.gccammelli.pandystudio.slicer

import io.github.gccammelli.pandystudio.io.Zip
import org.w3c.dom.Element
import java.io.StringReader
import javax.xml.parsers.DocumentBuilderFactory
import org.xml.sax.InputSource
import org.xml.sax.SAXException

/** Rejects unsafe per-object or per-layer overrides before invoking the engine. */
object PhoneScope {
    /** The files whose content is checked; of the others only the names matter. */
    private val DOCUMENTS = setOf("metadata/model_settings.config", "metadata/layer_config_ranges.xml")

    fun check(model: ByteArray, settings: Map<String, String>) = check(Zip.read(model), settings, onePlate = false)

    /**
     * For a plate from the editor, which is one plate without settings of its own for the whole project: the job brings
     * the presets. Objects may carry settings, such as their filament, but no blocked one.
     */
    fun checkEditor(model: ByteArray) {
        // Only the settings are unpacked: the model itself can be hundreds of MB (PlacedObjects).
        val entries = Zip.read(model) { it.lowercase() in DOCUMENTS }
        require(entries.keys.none { it.equals("Metadata/project_settings.config", ignoreCase = true) }) {
            "This project has its own settings, which the editor's job would replace."
        }
        check(entries, emptyMap(), onePlate = true)
    }

    private fun check(entries: Map<String, ByteArray>, settings: Map<String, String>, onePlate: Boolean = false) {
        val names = entries.keys.associateBy { it.lowercase() }
        // Which of the two the engine reads isn't the same question as which was checked here.
        require(names.size == entries.size) { "This project has files whose names differ only in capitals." }
        require("metadata/slic3r_pe_model.config" !in names) { "This project has unsupported third-party object settings." }
        fun document(name: String): org.w3c.dom.Document? {
            val path = names[name] ?: return null
            return try {
                // Android's XML parser does not implement Xerces' disallow-doctype-decl flag. Decode as UTF-8
                // ourselves and reject declarations before the parser sees them; an entity resolver is a second
                // boundary. A StringReader also prevents an XML encoding declaration bypassing this check.
                val xml = entries.getValue(path).decodeToString(throwOnInvalidSequence = true)
                require('\u0000' !in xml && !Regex("<!\\s*DOCTYPE", RegexOption.IGNORE_CASE).containsMatchIn(xml))
                val builder = DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }.newDocumentBuilder()
                builder.setEntityResolver { _, _ -> throw SAXException("External entities are not permitted") }
                builder.parse(InputSource(StringReader(xml)))
            }
            catch (_: Exception) { throw IllegalArgumentException("The project's object settings could not be checked.") }
        }
        document("metadata/model_settings.config")?.let { doc ->
            require(!onePlate || doc.getElementsByTagName("plate").length <= 1) { "This project has more than one plate." }
            val nodes = doc.getElementsByTagName("*")
            for (i in 0 until nodes.length) {
                val item = nodes.item(i) as? Element ?: continue
                if (item.localName != "metadata" && item.tagName.substringAfterLast(':') != "metadata") continue
                val key = item.getAttribute("key")
                require(key !in BLOCKED_OPTIONS) { "This project contains blocked object settings." }
                var parent = item.parentNode
                while (parent is Element) {
                    if (parent.tagName.substringAfterLast(':') in setOf("object", "part", "volume")) {
                        require(key !in settings) { "This project has conflicting object settings." }
                    }
                    parent = parent.parentNode
                }
            }
        }
        if ("layer_height" in settings) require("metadata/layer_heights_profile.txt" !in names) { "This project has a variable layer-height profile." }
        document("metadata/layer_config_ranges.xml")?.let { doc ->
            val nodes = doc.getElementsByTagName("*")
            for (i in 0 until nodes.length) {
                val node = nodes.item(i) as? Element ?: continue
                val key = node.getAttribute("opt_key")
                require(key !in BLOCKED_OPTIONS && key !in settings) { "This project has conflicting layer settings." }
            }
        }
    }
}
