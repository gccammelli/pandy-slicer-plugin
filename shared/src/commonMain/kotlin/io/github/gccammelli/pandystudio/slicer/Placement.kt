package io.github.gccammelli.pandystudio.slicer

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.double
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Keeps an editor plate as the user laid it out. Both engines' command lines rearrange a plain 3MF unless told not to:
 * objects end up near the middle of the plate, and Bambu Studio may turn them. Without that step they also stop doing
 * two things that came with it, which this takes over: finding the prime tower a place on the plate ([place]) and
 * noticing an object that isn't on it ([check]).
 */
object Placement {
    /**
     * How far the tower's front left corner stands from the left and back edge at least: as far as both engines' own place
     * (X 15, Y 220: wipe_tower_x and wipe_tower_y in PrintConfig.cpp) does on a 256 mm plate. A tower that needs more room,
     * because the print is tall or its brim or ribs are large, stands further in ([PrimeTower]).
     */
    private const val TOWER_LEFT = 15
    private const val TOWER_BACK = 36
    /** The least distance between the tower's brim and the left edge. */
    private const val EDGE = 1
    /** What both engines call the tower in plate_N.json, next to the objects. */
    private const val TOWER_NAME = "wipe_tower"
    private const val TOWER_ID = 1000

    /** CLI_GCODE_PATH_CONFLICTS, in both engines: printed lines of two objects, or of an object and the tower, cross. */
    private const val PATH_CONFLICT = -101
    /** CLI_OBJECT_COLLISION_IN_LAYER_PRINT, in both engines: something stands in an area the printer keeps free. */
    private const val BLOCKED_AREA = -64
    /** CLI_SLICING_ERROR, in both engines: slicing failed, for any reason. */
    private const val SLICING_ERROR = -100
    /** CLI_GCODE_PATH_OUTSIDE, only used by Bambu Studio: something is printed off the plate, or too high. It doesn't say what. */
    private const val OUTSIDE = -104

    /** The arguments that make both engines slice the plate as placed, for printer preset [printer] and the plate's [tower]. */
    fun arguments(printer: Preset?, tower: PrimeTower? = null): List<String> = listOf("--arrange", "0") +
        place(printer, tower).let { if (it == null) emptyList() else listOf("--wipe-tower-x=${it.first}", "--wipe-tower-y=${it.second}") }

    /**
     * Where the prime tower's front left corner goes: the back left corner of the part every nozzle reaches (the H2D's and
     * X2D's right nozzle doesn't reach the left edge), with room for the whole [tower]. A plate without one keeps the least
     * distance, so its G-code doesn't depend on this. The engines' own place is off the A1 mini's plate, and nearer the
     * middle of a 320 mm deep one, where the objects are. OrcaSlicer fits its own to the height, but not to what each nozzle
     * reaches, and not together with --arrange 0.
     * It goes on the command line because OrcaSlicer ignores it in a process preset. Null when the preset has no plate.
     */
    fun place(printer: Preset?, tower: PrimeTower? = null): Pair<Int, Int>? {
        val plate = area(printer?.get("printable_area")) ?: return null
        val reached = (printer?.get("extruder_printable_area") as? Setting.Many)?.values.orEmpty()
            .mapNotNull { area(Setting.Many(it.split(','))) }.fold(plate) { a, b ->
                Area(max(a.minX, b.minX), max(a.minY, b.minY), min(a.maxX, b.maxX), min(a.maxY, b.maxY))
            }
        val printed = tower?.takeIf { it.printed }
        val left = max(TOWER_LEFT.toDouble(), printed?.let { it.before + EDGE } ?: 0.0)
        val back = max(TOWER_BACK.toDouble(), printed?.behind ?: 0.0)
        return ceil(reached.minX + left).toInt() to floor(reached.maxY - back).toInt()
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
            checkNotNull(listed) { "The sliced file doesn't list its objects." }.count { !isTower(it.jsonObject) }
        }
        val missing = placed - printed
        check(missing <= 0) {
            if (missing == 1) "An object is off the plate and would not be printed. Move it onto the plate and slice again."
            else "$missing objects are off the plate and would not be printed. Move them onto the plate and slice again."
        }
        check(missing == 0) { "The sliced file has objects that aren't on the plate." }
    }

    /** A rectangle of the plate in mm: left, front, right, back. */
    data class Box(val left: Double, val front: Double, val right: Double, val back: Double) {
        fun holds(o: Box) = o.left >= left && o.front >= front && o.right <= right && o.back <= back
    }

    /**
     * Fails when an object of the [sliced] plate stands inside the prime tower, and returns the tower's box, brim and ribs
     * included, or null without a tower. Both engines refuse an object that crosses the tower's outline, but not one wholly
     * within it: with several filaments the two print in the same place. Boxes that only overlap are fine, because the
     * ribs of a tall tower reach far past its body. An object of separate pieces needs its mesh ([PlacedObjects.pieceWithin]).
     */
    fun checkTower(sliced: Map<String, ByteArray>): Box? {
        var found: Box? = null
        for (bytes in sliced.filterKeys { PLATE.matches(it) }.values) {
            val listed = runCatching { Json.parseToJsonElement(bytes.decodeToString()).jsonObject["bbox_objects"] as JsonArray }.getOrNull() ?: continue
            val (towers, objects) = listed.partition { isTower(it.jsonObject) }
            val tower = towers.firstOrNull()?.let { box(it.jsonObject) } ?: continue
            check(objects.none { entry -> box(entry.jsonObject)?.let(tower::holds) == true }) { inTower(tower) }
            found = tower
        }
        return found
    }

    /** What to tell the user about an object inside the [tower]. */
    fun inTower(tower: Box): String = "An object stands where the prime tower prints: X ${tower.left.roundToInt()} to ${tower.right.roundToInt()} mm, " +
        "Y ${tower.front.roundToInt()} to ${tower.back.roundToInt()} mm. Move it away from there and slice again."

    private fun isTower(o: JsonObject) = o["name"]?.jsonPrimitive?.contentOrNull == TOWER_NAME && o["id"]?.jsonPrimitive?.contentOrNull == "$TOWER_ID"

    private fun box(o: JsonObject): Box? = runCatching {
        (o["bbox"] as JsonArray).map { it.jsonPrimitive.double }.takeIf { it.size == 4 }?.let { Box(it[0], it[1], it[2], it[3]) }
    }.getOrNull()

    /**
     * Whether a line of the engine's output is its refusal of the prime tower's place (sequential_print_clearance_valid and
     * _make_wipe_tower in Print.cpp): "Prime tower is partially outside the printable area, and it cannot be printed." Orca
     * prints that by itself, Bambu Studio's log has it behind [VALIDATION]. "Too close to others" and "there may be
     * collisions" are only warnings.
     */
    fun refusesTower(kind: EngineKind, line: String): Boolean {
        val reason = if (kind == EngineKind.BAMBU) line.substringAfter(VALIDATION, "") else line
        return reason.startsWith("Prime tower is", ignoreCase = kind == EngineKind.BAMBU) &&
            ("cannot be printed" in reason || "collisions will be caused" in reason)
    }
    private const val VALIDATION = "got error when validate: "

    /**
     * What to tell the user instead of the engine's own message, or null to keep that. The engines suggest moving the prime
     * tower, which Pandy neither shows nor lets the user move, or only say to look at the plate in the desktop slicer.
     * [place] is where the job put the [tower]; [towerRefused] whether the engine's output had a line that [refusesTower].
     */
    fun refusal(outcome: SliceOutcome?, place: Pair<Int, Int>?, tower: PrimeTower?, towerRefused: Boolean): String? {
        val printed = tower?.printed == true
        return when (outcome?.returnCode) {
            BLOCKED_AREA -> if (towerRefused) doesNotFit(tower) else "Something is in a part of the plate that has to stay free, such as " +
                "the front left corner on an X1 or P1. Move your objects away from it and slice again."
            SLICING_ERROR -> if (towerRefused) doesNotFit(tower) else null
            OUTSIDE -> "Something would be printed outside the area the printer can reach, or higher than it can print. " + when {
                !printed -> "It can be the brim or supports of an object near the edge, or an object as tall as the printer allows. Move your " +
                    "objects away from the edge or make them less tall, and slice again."
                tower.turned -> "It can be the prime tower, because it is turned: set its rotation angle to 0. Or it is the brim or supports of an " +
                    "object near the edge, or an object as tall as the printer allows."
                else -> "It can be the brim or supports of an object near the edge, an object as tall as the printer allows, or the prime tower. " +
                    "Move your objects away from the edge. ${needsLess(tower)}"
            }
            PATH_CONFLICT -> "Objects overlap on the plate. Move them apart and slice again." + if (!printed || place == null) "" else
                " If they are apart, one may stand where the prime tower goes, from about X ${place.first} mm, Y ${place.second} mm at the back left of the plate: keep that corner free."
            else -> null
        }
    }

    private fun doesNotFit(tower: PrimeTower?): String = "The prime tower doesn't fit on the plate" + when {
        tower?.turned == true -> ", because it is turned. Set its rotation angle to 0 and slice again."
        tower?.filaments == 1 -> ". ${needsLess(tower)} With one filament, a traditional timelapse needs no tower."
        else -> ". ${needsLess(tower)}"
    }

    private fun needsLess(tower: PrimeTower?): String =
        if (tower != null && tower.filaments > 1) "The tower gets deeper the taller the print is, and the more each filament change purges. Make the " +
            "print less tall, lower the filaments' prime volume, or give the tower a smaller brim and shorter ribs."
        else "The tower gets deeper the taller the print is. Make the print less tall, or give the tower a smaller brim and shorter ribs."
}
