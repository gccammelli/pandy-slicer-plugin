package io.github.gccammelli.pandystudio.slicer

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min

/**
 * Keeps an editor plate as the user laid it out. Both engines' command lines rearrange a plain 3MF unless told not to:
 * objects end up near the middle of the plate, and Bambu Studio may turn them. Without that step they also stop doing
 * two things that came with it, which this takes over: finding the prime tower a place on the plate ([tower]) and
 * noticing an object that isn't on it ([check]).
 */
object Placement {
    /**
     * How far the tower's front left corner stands from the left and back edge: as far as both engines' own place (X 15,
     * Y 220: wipe_tower_x and wipe_tower_y in PrintConfig.cpp) does on a 256 mm plate. Brim and ribs reach up to 3.5 mm
     * further left and forward. With one filament the whole tower ends at most 12 mm behind this corner; with two, at most
     * 34 mm at layers of 0.08 mm or more. With two at thinner layers, or with three or more, it can be too deep for this
     * room, which the engines refuse: to be solved before Studio lets a plate have several filaments.
     */
    private const val TOWER_LEFT = 15
    private const val TOWER_BACK = 36
    /** What both engines call the tower in plate_N.json, next to the objects. */
    private const val TOWER_NAME = "wipe_tower"
    private const val TOWER_ID = 1000

    /** CLI_GCODE_PATH_CONFLICTS, in both engines: printed lines of two objects, or of an object and the tower, cross. */
    private const val PATH_CONFLICT = -101
    /** CLI_OBJECT_COLLISION_IN_LAYER_PRINT, in both engines: something stands in an area the printer keeps free. */
    private const val BLOCKED_AREA = -64

    /** The arguments that make both engines slice the plate as placed, for printer preset [printer]. */
    fun arguments(printer: Preset?): List<String> = listOf("--arrange", "0") +
        tower(printer).let { if (it == null) emptyList() else listOf("--wipe-tower-x=${it.first}", "--wipe-tower-y=${it.second}") }

    /**
     * Where the prime tower goes, if the plate needs one: the back left corner of the part every nozzle reaches (the
     * H2D's and X2D's right nozzle doesn't reach the left edge). The engines' own place is off the A1 mini's plate, and
     * nearer the middle of a 320 mm deep one, where the objects are.
     * It goes on the command line because OrcaSlicer ignores it in a process preset. Null when the preset has no plate.
     */
    fun tower(printer: Preset?): Pair<Int, Int>? {
        val plate = area(printer?.get("printable_area")) ?: return null
        val reached = (printer?.get("extruder_printable_area") as? Setting.Many)?.values.orEmpty()
            .mapNotNull { area(Setting.Many(it.split(','))) }.fold(plate) { a, b ->
                Area(max(a.minX, b.minX), max(a.minY, b.minY), min(a.maxX, b.maxX), min(a.maxY, b.maxY))
            }
        return ceil(reached.minX + TOWER_LEFT).toInt() to floor(reached.maxY - TOWER_BACK).toInt()
    }

    private class Area(val minX: Double, val minY: Double, val maxX: Double, val maxY: Double)

    /** The rectangle round an outline such as "0x0", "256x0", "256x256", "0x256". */
    private fun area(outline: Setting?): Area? {
        val points = (outline as? Setting.Many)?.values.orEmpty().map { p ->
            val (x, y) = p.trim().split('x').map { it.toDoubleOrNull() }.takeIf { it.size == 2 } ?: return null
            (x ?: return null) to (y ?: return null)
        }
        if (points.size < 3) return null
        return Area(points.minOf { it.first }, points.minOf { it.second }, points.maxOf { it.first }, points.maxOf { it.second })
    }

    private val PLATE = Regex("Metadata/plate_\\d+\\.json")

    /**
     * Fails unless all [placed] objects of the plate are in the [sliced] 3MF's files. An engine that doesn't rearrange
     * refuses an object that is partly off the plate, but silently leaves out one that is off it altogether.
     */
    fun check(placed: Int, sliced: Map<String, ByteArray>) {
        val plates = sliced.filterKeys { PLATE.matches(it) }.values
        check(plates.isNotEmpty()) { "The sliced file doesn't list its objects." }
        val printed = plates.sumOf { bytes ->
            val listed = runCatching { Json.parseToJsonElement(bytes.decodeToString()).jsonObject["bbox_objects"] as JsonArray }.getOrNull()
            checkNotNull(listed) { "The sliced file doesn't list its objects." }.count { entry ->
                val o = entry.jsonObject
                o["name"]?.jsonPrimitive?.contentOrNull != TOWER_NAME || o["id"]?.jsonPrimitive?.contentOrNull != "$TOWER_ID"
            }
        }
        val missing = placed - printed
        check(missing <= 0) {
            if (missing == 1) "An object is off the plate and would not be printed. Move it onto the plate and slice again."
            else "$missing objects are off the plate and would not be printed. Move them onto the plate and slice again."
        }
        check(missing == 0) { "The sliced file has objects that aren't on the plate." }
    }

    /**
     * What to tell the user instead of the engine's own message, or null to keep that. For crossing lines the engine
     * suggests moving the prime tower, which Pandy neither shows nor lets the user move; for a blocked area it only
     * says to look at the plate in the desktop slicer.
     */
    fun refusal(outcome: SliceOutcome?, printer: Preset?): String? {
        if (outcome?.returnCode == BLOCKED_AREA) return "Something is in a part of the plate that has to stay free, such as " +
            "the front left corner on an X1 or P1. Move your objects away from it and slice again."
        if (outcome?.returnCode != PATH_CONFLICT) return null
        val tower = tower(printer)?.let { (x, y) -> " If they are apart, one may stand where the prime tower goes, from about X $x mm, Y $y mm at the back left of the plate: keep that corner free." }
        return "Objects overlap on the plate. Move them apart and slice again." + tower.orEmpty()
    }
}
