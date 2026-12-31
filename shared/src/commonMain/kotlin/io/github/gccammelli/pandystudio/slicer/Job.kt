package io.github.gccammelli.pandystudio.slicer

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * One slice request: the plate (a plain 3MF), Bambu system presets, and the user's changes to them. [files] and
 * [arguments] are exactly what the equivalence tests give both the official Bambu Studio and the engine
 * (equivalence/pandy_equiv/cases.py `materialise`): user presets that inherit the system ones, and the CLI line.
 */
data class SliceJob(
    val model3mf: ByteArray,
    val printer: String,
    val process: String,
    val filaments: List<String>,
    val processOverrides: Map<String, Setting> = emptyMap(),
    /** The user's changes to each filament's preset, in [filaments] order; empty when none is changed. */
    val filamentOverrides: List<Map<String, Setting>> = emptyList(),
    /** The printer preset's include templates (PresetLibrary.includes): its start and end G-code. */
    val printerIncludes: Map<String, Setting> = emptyMap(),
    /**
     * The printer's nozzle flow type for each extruder (index 0 is the left one), as the slicer names them
     * ([NOZZLE_VOLUME_TYPES]), or null for the slicer's default (Standard everywhere). The slicer picks each extruder's
     * settings variant (High Flow speeds, for instance) from it and records it in the sliced file, which the printer
     * checks against the nozzles it has.
     */
    val nozzleVolumeTypes: List<String>? = null,
    /** The plate's highest point in mm (PlacedObjects), or null when it isn't known. Only the prime tower's place depends on it. */
    val plateHeight: Double? = null,
    /**
     * Each filament's colour ("#RRGGBB"), or null. The engines work out from them how much a change from one filament to the
     * next has to flush. Bambu Studio slices no plate that changes filaments without them; OrcaSlicer takes a colour of its own.
     */
    val filamentColors: List<String>? = null,
    /** The nozzle each filament is printed with on a two-nozzle printer (1 is the left one, 2 the right), or null to let the engine choose. */
    val filamentMap: List<Int>? = null,
    /** Whether objects on the plate bring their own layer heights. Only the prime tower's place depends on it. */
    val ownLayers: Boolean = false,
) {
    init {
        require(filamentOverrides.isEmpty() || filamentOverrides.size == filaments.size) { "Invalid filament settings." }
        require(filamentColors == null || filamentColors.size == filaments.size && filamentColors.all(COLOR::matches)) { "Invalid filament colors." }
        require(filamentMap == null || filamentMap.size == filaments.size && filamentMap.all { it in 1..MAX_EXTRUDERS }) { "Invalid filament map." }
        nozzleVolumeTypes?.let { t ->
            require(t.size in 1..MAX_EXTRUDERS && t.all { it in NOZZLE_VOLUME_TYPES }) { "Invalid nozzle volume type." }
        }
    }

    /** File name -> contents, written into an empty job directory. */
    fun files(): Map<String, ByteArray> {
        val out = linkedMapOf<String, ByteArray>("model.3mf" to model3mf)
        out["machine.json"] = json(JsonObject(buildJsonObject {
            put("type", "machine"); put("name", "case printer"); put("from", "User"); put("inherits", printer)
            put("printer_settings_id", "case printer")
        } + printerIncludes.mapValues { it.value.json }))
        out["process.json"] = json(JsonObject(buildJsonObject {
            put("type", "process"); put("name", "case process"); put("from", "User"); put("inherits", process)
            put("print_settings_id", "case process"); put("compatible_printers", JsonArray(listOf(JsonPrimitive(printer))))
        } + processOverrides.filterKeys { it !in BLOCKED_OPTIONS }.mapValues { it.value.json }))
        filaments.forEachIndexed { i, f ->
            val name = "case filament ${i + 1}"
            out["filament${i + 1}.json"] = json(JsonObject(buildJsonObject {
                put("type", "filament"); put("name", name); put("from", "User"); put("inherits", f)
                put("filament_settings_id", JsonArray(listOf(JsonPrimitive(name))))
                put("compatible_printers", JsonArray(listOf(JsonPrimitive(printer))))
            } + filamentOverrides.getOrNull(i).orEmpty().filterKeys { it !in BLOCKED_OPTIONS }.mapValues { it.value.json }))
        }
        return out
    }

    /**
     * [nozzleVolumeTypes] has one entry per extruder of the printer: Bambu Studio's command line reads past a shorter
     * list on a two-extruder printer. A [filamentMap] is for a printer with two. Both engines' job preparations call it.
     */
    fun checkNozzles(library: PresetLibrary) {
        if (nozzleVolumeTypes == null && filamentMap == null) return
        // The effective count: an override of nozzle_diameter changes what the engine slices for.
        val diameters = processOverrides["nozzle_diameter"] ?: printerIncludes["nozzle_diameter"]
            ?: requireNotNull(library.preset(printer)) { "Missing slicer preset: $printer" }.values["nozzle_diameter"]
        val extruders = (diameters as? Setting.Many)?.values?.size ?: 1
        require(nozzleVolumeTypes == null || nozzleVolumeTypes.size == extruders) { "The nozzle volume types don't match the printer's $extruders extruder(s)." }
        require(filamentMap == null || extruders > 1) { "The printer has one nozzle for all filaments." }
    }

    /** The CLI does not reliably resolve system inheritance for externally loaded presets. */
    fun resolvedFiles(library: PresetLibrary): Map<String, ByteArray> {
        require((processOverrides.keys + filamentOverrides.flatMap { it.keys } + printerIncludes.keys).none { it in BLOCKED_OPTIONS }) {
            "Blocked slicer option in job."
        }
        checkNozzles(library)
        val originals = files()
        fun merge(file: String, preset: String): ByteArray {
            val values = requireNotNull(library.preset(preset)) { "Missing slicer preset: $preset" }.values
                .filterKeys { it !in BLOCKED_OPTIONS }.mapValues { it.value.json }
            val overrides = Json.parseToJsonElement(originals.getValue(file).decodeToString()) as JsonObject
            return json(JsonObject(values + overrides.filterKeys { it !in BLOCKED_OPTIONS }))
        }
        return originals.toMutableMap().apply {
            put("machine.json", merge("machine.json", printer))
            put("process.json", merge("process.json", process))
            filaments.forEachIndexed { i, name -> put("filament${i + 1}.json", merge("filament${i + 1}.json", name)) }
        }
    }

    /**
     * The slicer's arguments, relative to the job directory; the runner appends --outputdir. The plate is sliced as the
     * user laid it out ([Placement]). Colours and nozzles go here because OrcaSlicer takes no colour from a filament preset,
     * and neither engine a filament map from a process preset.
     */
    fun arguments(library: PresetLibrary): List<String> = listOf(
        "--load-settings", "machine.json;process.json",
        "--load-filaments", filaments.indices.joinToString(";") { "filament${it + 1}.json" },
    ) + nozzleVolumeTypes.orEmpty().let { if (it.isEmpty()) emptyList() else listOf("--nozzle-volume-type", it.joinToString(",")) } +
        filamentColors.orEmpty().let { if (it.isEmpty()) emptyList() else listOf("--filament-colour", it.joinToString(";")) } +
        filamentMap.orEmpty().let { if (it.isEmpty()) emptyList() else listOf("--filament-map-mode", "Manual", "--filament-map", it.joinToString(",")) } +
        Placement.arguments(library.preset(printer), tower(library)) + listOf(
        "--slice", "0", "--export-3mf", OUTPUT, "model.3mf",
    )

    /** The prime tower this job may get. */
    fun tower(library: PresetLibrary): PrimeTower {
        val process = library.preset(process); val printer = library.preset(printer)
        fun get(key: String) = processOverrides[key] ?: process?.get(key) ?: printerIncludes[key] ?: printer?.get(key)
        // The volume for a change between nozzles of one extruder only counts where an extruder has several.
        val swaps = (get("extruder_max_nozzle_count") as? Setting.Many)?.values.orEmpty().any { (it.toIntOrNull() ?: 1) > 1 }
        val primes = filaments.mapIndexed { i, name ->
            val filament = library.preset(name)
            fun values(key: String) = (filamentOverrides.getOrNull(i)?.get(key) ?: filament?.get(key)).let { v -> if (v is Setting.Many) v.values else listOfNotNull(v?.first) }.mapNotNull { it.toDoubleOrNull() }
            (values("filament_prime_volume") + if (swaps) values("filament_prime_volume_nc") else emptyList()).maxOrNull() ?: PrimeTower.PRIME
        }
        return PrimeTower(filaments.size, plateHeight, primes, ownLayers, ::get)
    }

    override fun equals(other: Any?) = other is SliceJob && other.model3mf.contentEquals(model3mf) && other.printer == printer &&
        other.process == process && other.filaments == filaments && other.processOverrides == processOverrides &&
        other.filamentOverrides == filamentOverrides && other.nozzleVolumeTypes == nozzleVolumeTypes && other.plateHeight == plateHeight &&
        other.filamentColors == filamentColors && other.filamentMap == filamentMap && other.ownLayers == ownLayers
    override fun hashCode() = (model3mf.contentHashCode() * 31 + printer.hashCode()) * 31 + nozzleVolumeTypes.hashCode()

    companion object {
        const val OUTPUT = "out.gcode.3mf"
        /** Extruders a printer has at most (the H2D and X2D have two). */
        const val MAX_EXTRUDERS = 2
        /**
         * The nozzle flow types both engines know (Bambu Studio 02.09.02.65's and OrcaSlicer 2.5.5's `nozzle_volume_type`).
         * "Hybrid" is the GUI's mix of several nozzles on one extruder, and Orca's "Extra High Flow" is unknown to Bambu.
         */
        val NOZZLE_VOLUME_TYPES = setOf("Standard", "High Flow", "TPU High Flow", "E3D High Flow")
        private val COLOR = Regex("#[0-9A-Fa-f]{6}")
        private val pretty = Json { prettyPrint = true }
        private fun json(o: JsonObject) = pretty.encodeToString(JsonObject.serializer(), o).encodeToByteArray()
    }
}

/**
 * Options the app never lets a user set: they make the slicer run programs (post-processing scripts) or name files.
 * Neither the settings screen nor a job carries them, so the G-code is always the slicer's own.
 */
val BLOCKED_OPTIONS = setOf("post_process", "filename_format", "gcode_substitutions")

/** A setting value as Bambu presets store it: a string, or a list of strings (one per filament or extruder). */
sealed class Setting {
    abstract val json: JsonElement
    data class One(val value: String) : Setting() { override val json get() = JsonPrimitive(value) }
    data class Many(val values: List<String>) : Setting() { override val json get() = JsonArray(values.map(::JsonPrimitive)) }
    val first get() = when (this) { is One -> value; is Many -> values.firstOrNull() ?: "" }
}
