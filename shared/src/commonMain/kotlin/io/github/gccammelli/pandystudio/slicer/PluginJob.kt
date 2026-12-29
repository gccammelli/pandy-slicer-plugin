package io.github.gccammelli.pandystudio.slicer

import kotlinx.serialization.json.*

/** Validates the small editor job description; model bytes are transported separately. */
object PluginJob {
    fun parse(text: String?, model: ByteArray, schema: Schema): SliceJob {
        require(text != null && text.length <= PhoneProtocol.MAX_JSON) { "Invalid editor job." }
        val root = Json.parseToJsonElement(text).jsonObject
        require(root.keys.all { it in setOf("version", "printer", "process", "filaments", "process_overrides", "filament_overrides", "printer_includes", "nozzle_volume_type", "filament_colors", "filament_map") }) { "Unsupported editor job field." }
        require(root["version"]?.jsonPrimitive?.intOrNull == 1) { "Unsupported protocol version." }
        fun name(value: JsonElement?): String {
            val s = (value as? JsonPrimitive)?.takeIf { it.isString }?.content ?: error("Missing preset.")
            require(s.isNotBlank() && s.length <= 200 && !s.startsWith('.') && s.none { it == '/' || it == '\\' || it.isISOControl() }) { "Invalid preset." }
            return s
        }
        val printer = name(root["printer"]); val process = name(root["process"])
        val filaments = (root["filaments"] as? JsonArray)?.map(::name) ?: error("Missing filaments.")
        require(filaments.size in 1..16) { "Invalid filaments." }
        fun settings(value: JsonElement?, includes: Boolean = false): Map<String, Setting> {
            val entries = value as? JsonObject ?: if (value == null) return emptyMap() else error("Invalid settings.")
            require(entries.size <= 1000) { "Too many settings." }
            return entries.mapValues { (key, value) ->
                require(key !in BLOCKED_OPTIONS && (includes || schema[key] != null)) { "Unsupported setting." }
                require(key.length <= 128 && key.all { it.isLetterOrDigit() || it == '_' }) { "Invalid setting name." }
                fun str(v: JsonElement): String = (v as? JsonPrimitive)?.takeIf { it.isString && it.content.length <= 32_000 }?.content ?: error("Invalid setting value.")
                when (value) {
                    is JsonArray -> { require(value.size <= 16); Setting.Many(value.map(::str)) }
                    else -> Setting.One(str(value))
                }
            }
        }
        // One object for all filaments, or a list with one for each.
        val filamentSettings = when (val field = root["filament_overrides"]) {
            is JsonArray -> { require(field.size == filaments.size) { "Invalid filament settings." }; field.map { settings(it) } }
            else -> settings(field).let { all -> if (all.isEmpty()) emptyList() else filaments.map { all } }
        }
        val volumeTypes = root["nozzle_volume_type"]?.let { v ->
            val list = (v as? JsonArray)?.map { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content }
            require(list != null && list.size in 1..SliceJob.MAX_EXTRUDERS && list.all { it != null && it in SliceJob.NOZZLE_VOLUME_TYPES }) { "Invalid nozzle volume type." }
            list.filterNotNull()
        }
        fun texts(field: String): List<String>? = root[field]?.let { v ->
            val list = (v as? JsonArray)?.map { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content }
            require(list != null && list.size == filaments.size && list.all { it != null && it.length <= 7 }) { "Invalid $field." }
            list.filterNotNull()
        }
        val colors = texts("filament_colors") // SliceJob checks what they say
        val map = texts("filament_map")?.map { requireNotNull(it.toIntOrNull()) { "Invalid filament_map." } }
        require(model.isNotEmpty() && model.size <= PhoneProtocol.MAX_MODEL) { "Invalid model size." }
        return SliceJob(model, printer, process, filaments, settings(root["process_overrides"]), filamentSettings, settings(root["printer_includes"], true), volumeTypes,
            filamentColors = colors, filamentMap = map)
    }
}
