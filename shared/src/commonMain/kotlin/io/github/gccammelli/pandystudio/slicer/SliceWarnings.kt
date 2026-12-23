package io.github.gccammelli.pandystudio.slicer

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/**
 * What the slicer warned about a plate it did slice ("It seems object … has floating regions. …"), as the desktop apps
 * show it next to the plate. The slice is good; the user decides whether to print it.
 *
 * OrcaSlicer lists every such warning in result.json. Bambu Studio keeps only the last one there (one object of
 * several), and logs each at warning level, which its command line leaves out unless asked ([arguments]).
 */
object SliceWarnings {
    /** result.json's class for them; any other class (a replaced config value) means the slice isn't what was asked for. */
    const val ORCA_CLASS = "slicing_warning_non_critical"
    /** CLI_SLICING_ERROR, in both engines. */
    private const val SLICING_ERROR = "-100"
    private const val MAX_WARNINGS = 20
    private const val MAX_LENGTH = 500
    /** BambuStudio.cpp: the slicing warnings, and what Print::validate() warns about before slicing. */
    private val LOG_MARKERS = listOf("found NON_CRITICAL slicing warnings: ", "got warnings: ")

    /** The engine arguments that make its log carry the warnings. They don't change the G-code. */
    fun arguments(kind: EngineKind): List<String> = if (kind == EngineKind.BAMBU) listOf("--debug", "2") else emptyList()

    /** The warning in a log line, or null. */
    fun fromLog(line: String): String? = LOG_MARKERS.firstNotNullOfOrNull { marker ->
        line.substringAfter(marker, "").trim().takeIf { it.isNotEmpty() }
    }

    /** Every warning of a finished slice, each once: [logged] ([fromLog]'s, in order), then what only result.json has. */
    fun collect(result: String?, logged: List<String>): List<String> {
        val root = parse(result)
        val orca = root?.objects("warnings").orEmpty().filter { it.text("class") == ORCA_CLASS }.mapNotNull { it.text("text") }
        return (logged + orca + plateMessages(root)).map { it.trim().take(MAX_LENGTH) }.filter { it.isNotEmpty() }.distinct().take(MAX_WARNINGS)
    }

    /**
     * [warnings], or null when there may have been some that weren't seen: Bambu's come from its log, so none means none
     * only when the log was read to its end ([logRead]). Orca's result.json has them all.
     */
    fun known(kind: EngineKind, warnings: List<String>, logRead: Boolean): List<String>? =
        warnings.takeIf { it.isNotEmpty() || logRead || kind == EngineKind.ORCA }

    /**
     * Why a plate was refused, when result.json has more than its general error text (layers with nothing to print). Only
     * the refused plate's own message counts, and only for the slicing error it comes with: after any other failure the
     * same field can hold a mere warning (floating regions).
     */
    fun refusal(result: String?): String? {
        val root = parse(result) ?: return null
        if (root.text("return_code") != SLICING_ERROR) return null
        val plate = root.text("plate_index") ?: return null
        return root.objects("sliced_plates").lastOrNull { it.text("id") == plate }?.text("warning_message")?.trim()?.take(MAX_LENGTH)?.takeIf { it.isNotEmpty() }
    }

    private fun plateMessages(root: JsonObject?) = root?.objects("sliced_plates").orEmpty().mapNotNull { it.text("warning_message") }.filter { it.isNotBlank() }
    private fun parse(text: String?): JsonObject? = runCatching { Json.parseToJsonElement(text!!).jsonObject }.getOrNull()
    private fun JsonObject.objects(key: String) = (get(key) as? JsonArray)?.mapNotNull { e: JsonElement -> e as? JsonObject }.orEmpty()
    private fun JsonObject.text(key: String) = runCatching { get(key)?.jsonPrimitive?.contentOrNull }.getOrNull()
}
