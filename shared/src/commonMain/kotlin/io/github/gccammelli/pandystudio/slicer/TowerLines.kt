package io.github.gccammelli.pandystudio.slicer

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * Refuses a plate on which an object prints where the prime tower prints. Both engines refuse one that crosses the tower's
 * outline, but not one wholly within it, not even one that only gets out above the tower's top. So the printed lines are
 * compared, layer by layer: the plate is cut into squares of [CELL] mm, and more than [SHARED] of them that have both a
 * line of the tower and one of anything else on the same layer refuse it. What stands in a hollow of the tower is fine.
 */
object TowerLines {
    private const val CELL = 0.4
    private const val SHARED = 3
    /** The squares reach from [LOW] mm for [SIDE] of them both ways: past every printer's plate. */
    private const val LOW = -50.0
    private const val SIDE = 1250
    private val PLATE = Regex("Metadata/plate_\\d+\\.json")
    private const val SETTINGS = "Metadata/project_settings.config"


    private fun settings(bytes: ByteArray?) = runCatching { Json.parseToJsonElement(bytes!!.decodeToString()).jsonObject }.getOrNull()

    /** Left, front, right and back of the plate the file was sliced for, null when its settings don't say. */
    private fun printableArea(settings: ByteArray?): List<Double>? = runCatching {
        val points = (settings(settings)!!["printable_area"] as JsonArray)
            .map { point -> point.jsonPrimitive.content.split("x").map { it.toDouble() } }
        listOf(points.minOf { it[0] }, points.minOf { it[1] }, points.maxOf { it[0] }, points.maxOf { it[1] })
    }.getOrNull()

    /**
     * Fails when an object prints into the tower of a plate, or the [sliced] 3MF's files can't tell, for want of memory too.
     * Each plate that lists a tower is compared by itself: a project can have plates with and without one.
     */
    fun check(sliced: Map<String, ByteArray>) =
        check(sliced) { name, read -> sliced[name]?.inputStream()?.bufferedReader()?.useLines(read) }

    /** Whether [check] needs the whole of the file of this name. The G-code it takes line by line. */
    fun needs(name: String): Boolean = name == SETTINGS || PLATE.matches(name)

    /** As above, with the files [needs] names in [sliced] and [lines] handing over another's lines, null without that file. */
    fun check(sliced: Map<String, ByteArray>, lines: (String, (Sequence<String>) -> Boolean?) -> Boolean?) {
        val area = printableArea(sliced[SETTINGS])
        // The tower is then printed below the layer it is printed with, and the nozzle goes down beside the print to do it.
        val sunken = runCatching { settings(sliced[SETTINGS])!!["wipe_tower_no_sparse_layers"]!!.jsonPrimitive.content == "1" }.getOrDefault(false)
        for ((name, list) in sliced) {
            if (!PLATE.matches(name)) continue
            val tower = runCatching { Placement.listedTower(list) }.getOrElse {
                throw IllegalStateException("Pandy couldn't check that no object prints where the prime tower does: the plate's list of objects can't be read. Slice again.", it)
            } ?: continue
            check(!sunken) { "Pandy can't check for collisions with \"No sparse layers\" on the prime tower. Turn it off and slice again." }
            val where = "X ${tower[0].roundToInt()} to ${tower[2].roundToInt()} mm, Y ${tower[1].roundToInt()} to ${tower[3].roundToInt()} mm"
            // The place is worked out before slicing; a tower that came out deeper than that must not be printed off the plate.
            check(area == null || tower[0] >= area[0] - 0.05 && tower[1] >= area[1] - 0.05 && tower[2] <= area[2] + 0.05 && tower[3] <= area[3] + 0.05) {
                "The prime tower reaches past the edge of the plate: $where. Use fewer filaments or a lower plate and slice again."
            }
            val unchecked = "Pandy couldn't check that no object prints where the prime tower does: $where. Move the objects further from there and slice again."
            val shared = try { lines(name.removeSuffix("json") + "gcode") { collides(it) } }
            catch (e: OutOfMemoryError) { throw IllegalStateException(unchecked, e) }
            check(shared != null) { unchecked }
            check(!shared) { "An object prints where the prime tower does: $where. Move it away from there and slice again." }
        }
    }

    /** Whether something prints into the tower, or null when the G-code has no tower lines to compare with. */
    internal fun collides(lines: Sequence<String>): Boolean? {
        // The layer that last put a line of the tower, or of anything else, into each square.
        val tower = IntArray(SIDE * SIDE)
        val other = IntArray(SIDE * SIDE)
        var layer = 1
        var shared = 0
        var found = false
        var towerSeen = false
        var x = 0.0; var y = 0.0; var e = 0.0
        var absolute = true; var absoluteE = true
        var feature = ""
        var inTower = false
        fun mark(px: Double, py: Double, isTower: Boolean) {
            val column = floor((px - LOW) / CELL).toInt(); val row = floor((py - LOW) / CELL).toInt()
            if (column !in 0 until SIDE || row !in 0 until SIDE) return
            val cell = row * SIDE + column
            val own = if (isTower) tower else other
            if (own[cell] == layer) return
            own[cell] = layer
            if ((if (isTower) other else tower)[cell] == layer && ++shared > SHARED) found = true
        }
        for (line in lines) {
            val text = line.trimStart()
            if (text.startsWith(';')) {
                val comment = text.substring(1).trim()
                when {
                    comment == "CHANGE_LAYER" -> { layer++; shared = 0 }
                    comment.startsWith("FEATURE:") -> feature = comment.substringAfter(':').trim()
                    comment.startsWith("TYPE:") -> feature = comment.substringAfter(':').trim()
                    comment == "WIPE_TOWER_START" -> inTower = true
                    comment == "WIPE_TOWER_END" -> inTower = false
                }
                continue
            }
            val words = text.substringBefore(';').split(' ', '\t').filter { it.isNotEmpty() }
            val command = words.firstOrNull() ?: continue
            when (command) {
                "G90" -> { absolute = true; continue }
                "G91" -> { absolute = false; continue }
                "M82" -> { absoluteE = true; continue }
                "M83" -> { absoluteE = false; continue }
                "G0", "G1", "G2", "G3", "G92" -> Unit
                else -> continue
            }
            var nx: Double? = null; var ny: Double? = null; var ne: Double? = null; var i = 0.0; var j = 0.0
            for (k in 1 until words.size) {
                val value = words[k].substring(1).toDoubleOrNull() ?: continue
                when (words[k][0]) { 'X' -> nx = value; 'Y' -> ny = value; 'E' -> ne = value; 'I' -> i = value; 'J' -> j = value }
            }
            if (command == "G92") { ne?.let { e = it }; continue }
            val toX = nx?.let { if (absolute) it else x + it } ?: x
            val toY = ny?.let { if (absolute) it else y + it } ?: y
            val extrudes = command != "G0" && ne != null && (if (absoluteE) ne > e else ne > 0)
            val arc = command == "G2" || command == "G3"
            val moves = toX != x || toY != y || arc && (i != 0.0 || j != 0.0)
            if (extrudes && moves) {
                val isTower = inTower || feature.equals("Prime tower", ignoreCase = true)
                // The printer's own start code and the skirt round everything aren't an object's.
                if (isTower || feature.isNotEmpty() && !feature.equals("Custom", ignoreCase = true) && !feature.equals("Skirt", ignoreCase = true)) {
                    if (isTower) towerSeen = true
                    if (arc) {
                        val cx = x + i; val cy = y + j; val radius = hypot(i, j)
                        val from = atan2(y - cy, x - cx)
                        var sweep = atan2(toY - cy, toX - cx) - from
                        if (command == "G2") { while (sweep >= -1e-9) sweep -= 2 * PI } else { while (sweep <= 1e-9) sweep += 2 * PI }
                        val steps = ceil(radius * kotlin.math.abs(sweep) / (CELL / 2)).toInt().coerceIn(1, 20_000)
                        for (step in 0..steps) { val angle = from + sweep * step / steps; mark(cx + radius * cos(angle), cy + radius * sin(angle), isTower) }
                    } else {
                        val steps = ceil(hypot(toX - x, toY - y) / (CELL / 2)).toInt().coerceIn(1, 20_000)
                        for (step in 0..steps) mark(x + (toX - x) * step / steps, y + (toY - y) * step / steps, isTower)
                    }
                    if (found) return true
                }
            }
            x = toX; y = toY
            if (ne != null) e = if (absoluteE) ne else e + ne
        }
        return if (towerSeen) false else null
    }
}
