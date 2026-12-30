package io.github.gccammelli.pandystudio.slicer

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/** Orca resolves inherited CLI presets through its user-preset registry. */
object OrcaJob {
    fun files(job: SliceJob, library: PresetLibrary): Map<String, ByteArray> {
        val files = job.resolvedFiles(library)
        val process = preset(files.getValue("process.json"))
        return files.mapValues { (name, bytes) ->
            if (!name.endsWith(".json")) bytes else {
                val preset = preset(bytes) + ("version" to JsonPrimitive(EngineKind.ORCA.version))
                JsonObject(if (name == "machine.json") preset + timelapseHeight(preset, process) + noScan(preset, process) else preset).toString().encodeToByteArray()
            }
        }
    }

    private fun preset(bytes: ByteArray) = Json.parseToJsonElement(bytes.decodeToString()).jsonObject

    /**
     * The printer's time-lapse G-code with a move to just above the layer behind it, for a smooth time-lapse.
     *
     * On the P1 and X1 printers that G-code moves to the layer's height inside a block the printer skips when it doesn't
     * record. Orca takes the height from there as reached (GCode::generate_timelapse_gcode) and doesn't name it again, so
     * without a Z hop the whole print would stay at the first layer's height. The added move ends above the layer, so Orca
     * travels to the next place first and then names the layer's height itself, as it does for other printers. By object,
     * Orca slices a smooth time-lapse only with a single object, so no next object starts below a finished one.
     */
    private fun timelapseHeight(machine: Map<String, JsonElement>, process: JsonObject): Map<String, JsonElement> {
        val gcode = (machine[TIMELAPSE] as? JsonPrimitive)?.contentOrNull ?: return emptyMap()
        val type = (process["timelapse_type"] as? JsonPrimitive)?.contentOrNull
        if (type != "1" || !LAYER_MOVE.containsMatchIn(gcode)) return emptyMap()
        return mapOf(TIMELAPSE to JsonPrimitive(gcode.trimEnd() + "\nG1 Z{layer_z + 0.4} F1200 ; also where the time-lapse is skipped\n"))
    }

    /**
     * The X1's first-layer scan switched off where the job asks for it, as Pandy does for objects printed one after another:
     * the scan would run between them. Orca takes this setting only from the printer and ignores it in a process.
     */
    private fun noScan(machine: Map<String, JsonElement>, process: JsonObject): Map<String, JsonElement> {
        fun scan(preset: Map<String, JsonElement>) = (preset[SCAN] as? JsonPrimitive)?.contentOrNull
        return if (scan(machine) == "1" && scan(process) == "0") mapOf(SCAN to JsonPrimitive("0")) else emptyMap()
    }

    private const val SCAN = "scan_first_layer"
    private const val TIMELAPSE = "time_lapse_gcode"
    /** The move that ends at exactly the layer's height; other printers' G-code ends above it, and Orca then names the height itself. */
    private val LAYER_MOVE = Regex("""(?m)^\s*G[0-3] .*\bZ\{layer_z\}""")

    /**
     * A slice counts only when Orca confirms the requested settings: a config value it replaced refuses the slice.
     * Warnings about the model ([SliceWarnings]) don't, as in Orca's own app. That is why the engine runs without
     * --strict, which fails the run for exactly those warnings and doesn't notice replaced values.
     */
    fun outcome(text: String?): SliceOutcome? {
        val result = SliceOutcome.parse(text) ?: return null
        if (!result.ok) return result
        val warnings = runCatching { Json.parseToJsonElement(text!!).jsonObject["warnings"] as? JsonArray }.getOrNull()
        // One without a readable text couldn't be shown, so it isn't passed over either.
        val confirmed = warnings != null && warnings.all { w ->
            runCatching { w.jsonObject["class"]?.jsonPrimitive?.content == SliceWarnings.ORCA_CLASS &&
                !w.jsonObject["text"]?.jsonPrimitive?.contentOrNull.isNullOrBlank() }.getOrDefault(false)
        }
        return if (confirmed) result else
            SliceOutcome(-1, "Orca reported warnings or could not confirm the requested settings. Check the slice log.")
    }

    /** Registry paths -> job input paths. Names match the names in SliceJob.files(). */
    fun presetLinks(filaments: Int): Map<String, String> {
        require(filaments in 1..16)
        return buildMap {
            put("user/default/machine/case printer.json", "machine.json")
            put("user/default/process/case process.json", "process.json")
            repeat(filaments) { i -> put("user/default/filament/case filament ${i + 1}.json", "filament${i + 1}.json") }
        }
    }
}
