package io.github.gccammelli.pandystudio.slicer

import kotlin.math.PI
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * The prime tower a plate gets, as far as its place depends on it. The engines make the tower deeper the taller it is, so
 * that it stays up, and refuse one that reaches over the plate's edge.
 *
 * [setting] gives a value of the job's process or printer preset with the user's changes, null for the engine's default.
 * [height] is the plate's highest point in mm above the bed without a raft, null when it isn't known. [primes] is what each
 * filament primes the nozzle with after a change, in mm³. [ownLayers]: objects bring their own layer heights.
 */
class PrimeTower(val filaments: Int, private val height: Double?, private val primes: List<Double> = List(filaments) { PRIME },
                 private val ownLayers: Boolean = false, private val setting: (String) -> Setting?) {
    private fun number(vararg keys: String): Double? =
        keys.firstNotNullOfOrNull(setting)?.first?.trim()?.toDoubleOrNull()?.takeIf { it.isFinite() }
    private fun flag(default: Boolean, vararg keys: String): Boolean =
        keys.firstNotNullOfOrNull(setting)?.first?.trim()?.let { it == "1" || it == "true" } ?: default

    private val nozzles = (setting("nozzle_diameter") as? Setting.Many)?.values.orEmpty().mapNotNull { it.toDoubleOrNull() }
    private val nozzle = nozzles.maxOrNull() ?: number("nozzle_diameter") ?: 0.4

    /** Whether an extruder swaps between several nozzles (H2C). Its tower comes out deeper with seven filaments or more. */
    private val swaps = (setting("extruder_max_nozzle_count") as? Setting.Many)?.values.orEmpty().any { (it.toIntOrNull() ?: 1) > 1 }

    /** The tower's lines stand apart by this much of their width. */
    private val gap get() = max(1.0, setting("prime_tower_infill_gap")?.first?.trim()?.removeSuffix("%")?.toDoubleOrNull()?.div(100) ?: GAP)

    /** Whether the plate gets a tower (Print::has_wipe_tower), if its filaments are changed at all. */
    val printed = flag(false, "enable_prime_tower") && (flag(false, "timelapse_type") ||
        flag(false, "enable_wrapping_detection") && (setting("wrapping_exclude_area") as? Setting.Many)?.values.orEmpty().size > 2 ||
        filaments > 1 && !flag(false, "spiral_mode"))

    /** Whether the user turned it. Its place doesn't allow for that, so it may reach over the plate's edge at any height. */
    val turned = (number("wipe_tower_rotation_angle") ?: 0.0) != 0.0

    /**
     * The tower is never taller than this. Unknown is as tall as the printer prints. A raft's layers are as high as the
     * print's or three quarters of the nozzle (Slicing.cpp), whichever is more; one more covers the gap above it.
     */
    private val top = run {
        val raft = max(0.0, number("raft_layers") ?: 0.0)
        (height ?: number("printable_height") ?: TALLEST) + if (raft > 0) (raft + 1) * max(0.8 * nozzle, number("layer_height") ?: 0.0) else 0.0
    }

    /** "Automatic" is a negative width: 8% of the height, up to 8 mm (WipeTower::get_auto_brim_by_height). */
    private val brim = run {
        val width = number("prime_tower_brim_width") ?: 3.0
        val wanted = if (width < 0) min(8.0, 0.08 * top) else width
        // Printed as whole lines, which can end up to a line further out (WipeTower::estimate_brim_real_width).
        if (wanted > 0) wanted + 1.25 * nozzle else 0.0
    }

    /** Bambu Studio's and OrcaSlicer's names. Orca's cone is a plain rectangle on a Bambu printer. */
    private val ribs = setting("wipe_tower_wall_type")?.let { it.first == "rib" } ?: flag(true, "prime_tower_rib_wall")
    /** The ribs' pointed ends push the brim out further than rounded ones. */
    private val pointed = ribs && !flag(true, "prime_tower_fillet_wall", "wipe_tower_fillet_wall")

    /** How far the tower reaches in front and to the left of its corner: only the brim does. */
    val before = if (pointed) brim * sqrt(2.0) else brim

    /**
     * How far it may reach behind its corner (WipeTower::rib_footprint_side, plus the brim). The ribs run diagonally across
     * the tower, and what they add lies behind and to the right of the corner. Negative extra length only takes back what
     * the height made them longer, so it isn't counted.
     *
     * With several filaments the tower may be deeper than its height asks for. [PURGE] is what two take when priming 30 mm³
     * at layers of 0.08 mm, or as much for each mm of layer, measured on both engines; more filaments, thinner layers and
     * larger prime volumes take what [changes] says. A
     * turned tower can need more than this: such a plate is refused by the engine ([Placement.refusal]).
     */
    val behind = run {
        val rib = if (ribs) (min(number("prime_tower_rib_width", "wipe_tower_rib_width") ?: RIB, max(depth(top), PURGE) / 2) +
            max(0.0, number("prime_tower_extra_rib_length", "wipe_tower_extra_rib_length") ?: 0.0)) / sqrt(2.0) else 0.0
        val stable = depth(top) + rib + before + SPARE
        // PURGE has the rounded default ribs in it. Changing nozzles takes a little more.
        val purge = if (filaments > 1) PURGE + (if (nozzles.size > 1) 1.0 else 0.0) + before + max(0.0, rib - RIB / sqrt(2.0)) + if (pointed) 1.5 else 0.0 else 0.0
        // Lines set further apart than by default, or a tower without ribs, can come out deeper than what was measured.
        // A change of nozzles rams besides, which on layers thinner than the usual 0.2 mm takes more than was measured.
        val heavy = ownLayers || (number("prime_tower_line_width") ?: 0.0) > 5 * nozzle || thinnest < 0.08 || nozzles.size > 1 && thinnest < USUAL_LAYER || !ribs || gap > GAP || primes.any { it > PRIME || it / thinnest > PURGE_MEASURED + 1e-6 }
        val changed = if (filaments > 1) changes() else 0.0
        val several = if (filaments > 2 || filaments == 2 && heavy) changed + max(rib, RIB / sqrt(2.0)) + before + SPARE + (if (pointed) 1.5 else 0.0) +
            (if (swaps && filaments > 6) SWAPPED else 0.0) else if (changed.isFinite()) 0.0 else changed
        // Not a number with settings no tower can be sliced with (layers thicker than a line is wide): [Placement] refuses.
        maxOf(stable, purge, several)
    }

    /** The thinnest layer the plate may have, the first one included. */
    private val thinnest: Double get() {
        val layer = number("layer_height")?.takeIf { it > 0 } ?: 0.2
        val least = if (!ownLayers) layer else (setting("min_layer_height") as? Setting.Many)?.values.orEmpty().mapNotNull { it.toDoubleOrNull() }.filter { it > 0 }.minOrNull() ?: 0.08
        val first = number("initial_layer_print_height", "initial_layer_height")?.takeIf { it > 0 } ?: layer
        return minOf(layer, least, first)
    }

    /**
     * How deep the tower gets when every filament is changed on one layer, without its ribs and brim, as both
     * engines plan it (WipeTower.cpp): each change primes in whole lines across the tower, and a change of nozzles rams 4 mm
     * of filament besides. A ribbed tower is made square. The engines take off what a filament that needs no change
     * saves; leaving that in is the margin, 4 to 21 mm on every tower measured (PrimeTowerTest).
     */
    private fun changes(): Double {
        val layer = thinnest
        // The profile's own line width, which some printers set wider (H3C, P3C). Zero leaves it to the engine.
        val line = number("prime_tower_line_width")?.takeIf { it > 0 } ?: (1.25 * nozzle)
        val rammed = number("prime_tower_ramming_line_width")?.takeIf { it > 0 } ?: (2.5 * nozzle)
        // A narrower tower still has a whole line between its walls.
        val width = max(3 * if (nozzles.size > 1) max(line, rammed) else line, number("prime_tower_width") ?: 35.0)
        fun lines(volume: Double, line: Double) = ceil(volume / (layer * (line - layer * (1 - PI / 4))) / (width - 2 * line)) * line
        val ramming = if (nozzles.size > 1) (filaments - 1) * lines(4 * PI * 1.75 * 1.75 / 4, rammed) else 0.0
        val depth = (line + primes.sumOf { lines(it, line) } + ramming) * gap
        val side = sqrt(depth * width)
        return line + if (ribs) side else max(side, depth)
    }

    companion object {
        private const val SPARE = 1.5
        /** The default width of a rib. */
        private const val RIB = 8.0
        private const val PURGE = 32.5
        private const val USUAL_LAYER = 0.2 - 1e-9
        /** Both engines' default infill gap. */
        private const val GAP = 1.5
        /** 30 mm³ at 0.08 mm, in mm³ for each mm of layer: the most two filaments were measured to fit into [PURGE]. */
        private const val PURGE_MEASURED = 375.0
        /** Measured on the H2C with eight filaments: the tower reached 0.6 mm past the room worked out without this. */
        private const val SWAPPED = 6.0
        /** What both engines prime with when a filament doesn't say, in mm³. */
        const val PRIME = 45.0
        /** Height to least depth, in mm: WipeTower::min_depth_per_height, WipeTower.cpp:1716 in Bambu Studio 02.09.02.65 and :1696 in OrcaSlicer 2.5.4. */
        private val DEPTHS = listOf(5.0 to 5.0, 100.0 to 20.0, 250.0 to 40.0, 350.0 to 60.0)
        private val TALLEST = DEPTHS.last().first

        /** The least depth of a tower [height] mm tall, without ribs and brim (WipeTower::get_limit_depth_by_height). */
        fun depth(height: Double): Double {
            if (height <= DEPTHS.first().first) return DEPTHS.first().second
            for ((low, high) in DEPTHS.zipWithNext())
                if (height < high.first) return low.second + (height - low.first) / (high.first - low.first) * (high.second - low.second)
            return DEPTHS.last().second
        }
    }
}
