package io.github.gccammelli.pandystudio.slicer

import java.io.IOException
import java.io.InputStream
import java.util.zip.ZipInputStream

/**
 * What stands on an editor plate: how many objects, and the plate's highest point in mm above the bed (null when the file
 * doesn't say it in a way this understands). Read in one pass, without unpacking the model into memory: it can be hundreds of MB.
 * Only for the plain 3MF Pandy's editor writes (ThreeMf.writePlain). Projects by others, which server mode slices, may
 * have comments or items that aren't to be printed, and never come here. [ownLayers]: objects bring their own layer heights.
 */
data class PlacedObjects(val count: Int, val height: Double?, val ownLayers: Boolean = false) {
    companion object {
        private const val MODEL = "3D/3dmodel.model"
        /** Where a 3MF says that objects have layer heights of their own: a variable profile, or height ranges. */
        private val LAYERS = setOf("Metadata/layer_heights_profile.txt", "Metadata/layer_config_ranges.xml")

        /**
         * Whether a connected piece of an object on the plate lies wholly inside [box] while the object as a whole may not: the
         * engine lists one box round all pieces, so [Placement.checkTower] can't see it. The mesh is only read when an object
         * reaches into the box at all. False for a file this can't read, which [read] leaves to the engine as well.
         */
        fun pieceWithin(model3mf: ByteArray, box: Placement.Box): Boolean = runCatching {
            if (!models(model3mf, ModelHeights()).reaches(MODEL, box)) false
            else models(model3mf, ModelHeights(meshes = true)).pieceWithin(MODEL, box)
        }.getOrDefault(false)

        private fun models(model3mf: ByteArray, into: ModelHeights): ModelHeights = ZipInputStream(model3mf.inputStream()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                if (entry.name.endsWith(".model")) into.read(entry.name, zip)
            }
            into
        }

        /**
         * Fails when the file is damaged before the plate's model or in it, or has none. Whatever else is wrong with it only
         * leaves the height unknown: the engine says what it thinks of the file.
         */
        fun read(model3mf: ByteArray): PlacedObjects = ZipInputStream(model3mf.inputStream()).use { zip ->
            val heights = ModelHeights()
            var readable = true
            var count: Int? = null
            var layers = false
            while (true) {
                val entry = try { zip.nextEntry } catch (e: Exception) { if (count == null) throw e; readable = false; null } ?: break
                if (entry.name in LAYERS) layers = true
                if (!entry.name.endsWith(".model")) continue
                val items = ItemCounter(zip)
                if (readable) readable = runCatching { heights.read(entry.name, items) }.isSuccess
                if (count == null) { val found = items.finish(); if (entry.name == MODEL) count = found }
            }
            requireNotNull(count) { "The model file has no plate." }
            require(count > 0) { "The plate has no objects." }
            PlacedObjects(count, if (readable) runCatching { heights.highest(MODEL) }.getOrNull() else null, layers)
        }
    }

    /** Counts the build items in what is read through it. */
    private class ItemCounter(private val source: InputStream) : InputStream() {
        private var count = 0
        private var matched = 0
        private var damage: IOException? = null
        override fun read(): Int { val one = ByteArray(1); return if (read(one, 0, 1) < 0) -1 else one[0].toInt() and 0xff }
        override fun read(b: ByteArray, off: Int, len: Int): Int {
            val n = try { source.read(b, off, len) } catch (e: IOException) { damage = e; throw e }
            // Local copies: this runs for every byte of a model.
            val item = ITEM; val start = item[0]; var matched = matched
            for (i in off until off + n) {
                val c = b[i]
                if (matched == 0) { if (c == start) matched = 1 }
                // '<' only starts the tag, so a failed match can begin again only at this very byte.
                else if (c == item[matched]) { if (++matched == item.size) { count++; matched = 0 } }
                else matched = if (c == start) 1 else 0
            }
            this.matched = matched
            return n
        }
        /** Reads the rest and says how many there were. Fails if any of it was damaged, also what was read before. */
        fun finish(): Int { damage?.let { throw it }; val rest = ByteArray(1 shl 16); while (read(rest, 0, rest.size) >= 0) { /* only counting */ }; return count }

        private companion object {
            /** A build item's tag. Nothing else in Pandy's plain 3MF can hold it: names are escaped. */
            val ITEM = "<item ".encodeToByteArray()
        }
    }
}

/**
 * Finds how high the build items of 3MF model files reach. Of each object only its box is kept, so one that is turned about
 * a level axis by less than a right angle can come out higher than it is, never lower.
 */
internal class ModelHeights(private val meshes: Boolean = false) {
    private class Shape {
        /** With meshes: x, y and z of each vertex, and the three vertex numbers of each triangle. */
        var points = FloatArray(0)
        var corners = IntArray(0)
        var pointCount = 0
        var cornerCount = 0
        fun point(v: DoubleArray) {
            if (pointCount + 3 > points.size) points = points.copyOf(maxOf(96, points.size * 2))
            for (axis in 0..2) points[pointCount++] = v[axis].toFloat()
        }
        fun corner(v: Int) {
            if (cornerCount == corners.size) corners = corners.copyOf(maxOf(96, corners.size * 2))
            corners[cornerCount++] = v
        }
        val min = DoubleArray(3) { Double.POSITIVE_INFINITY }
        val max = DoubleArray(3) { Double.NEGATIVE_INFINITY }
        val parts = ArrayList<Part>()
    }
    /** A build item or component: an object, and the 3MF's twelve numbers that place it. */
    private class Part(val file: String, val id: String, val transform: DoubleArray)
    private class Model(val unit: Double) { val objects = HashMap<String, Shape>(); val items = ArrayList<Part>() }

    private val models = HashMap<String, Model>()
    private var visits = 0

    /** Reads model file [name]; fails on anything that isn't well-formed. */
    fun read(name: String, input: InputStream) {
        val xml = Tags(input, if (meshes) KNOWN + "triangle" else KNOWN)
        var model: Model? = null
        var shape: Shape? = null
        while (xml.next()) when (xml.name) {
            "vertex" -> { val s = requireNotNull(shape); for (axis in 0..2) { val v = xml.coordinates[axis]; require(v.isFinite()); if (v < s.min[axis]) s.min[axis] = v; if (v > s.max[axis]) s.max[axis] = v }; if (meshes) s.point(xml.coordinates) }
            "triangle" -> { val s = requireNotNull(shape); for (corner in CORNERS) s.corner(requireNotNull(xml[corner]).toInt()) }
            "model" -> model = Model(UNITS.getValue(xml["unit"] ?: "millimeter")).also { models[name] = it }
            "object" -> shape = Shape().also { requireNotNull(model).objects[requireNotNull(xml["id"])] = it }
            "component" -> requireNotNull(shape).parts += part(name, xml)
            "item" -> requireNotNull(model).items += part(name, xml)
        }
        requireNotNull(model)
    }

    private fun part(file: String, xml: Tags) = Part(xml["path"]?.removePrefix("/") ?: file, requireNotNull(xml["objectid"]),
        xml["transform"]?.trim()?.split(' ')?.filter { it.isNotEmpty() }?.map { it.toDouble() }?.toDoubleArray()?.also { t -> require(t.size == 12 && t.all { it.isFinite() }) }
            ?: doubleArrayOf(1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0))

    /** The highest point of all build items of model file [name] in mm, or their whole height if they start below the bed. */
    fun highest(name: String): Double? {
        val model = models.getValue(name)
        val tops = model.items.map { top(it, model, UP, 0) }
        val bottoms = model.items.map { -top(it, model, DOWN, 0) }
        val highest = tops.indices.maxOfOrNull { maxOf(tops[it], tops[it] - bottoms[it]) } ?: return null
        return (highest * model.unit).takeIf { it.isFinite() && it > 0 }
    }

    /** Whether a build item of model file [name] reaches into [box], seen from above. */
    fun reaches(name: String, box: Placement.Box): Boolean {
        val model = models.getValue(name)
        return model.items.any { item ->
            val far = SIDES.map { top(item, model, it, 0) * model.unit }
            -far[1] < box.right && far[0] > box.left && -far[3] < box.back && far[2] > box.front
        }
    }

    /** Whether a connected piece of a mesh, as a build item of model file [name] places it, lies wholly inside [box]. */
    fun pieceWithin(name: String, box: Placement.Box): Boolean {
        val model = models.getValue(name)
        // What "no further than" means for each of SIDES, in the model's units.
        val limits = doubleArrayOf(box.right, -box.left, box.back, -box.front).map { it / model.unit }.toDoubleArray()
        return model.items.any { pieceWithin(it, model, SIDES, limits, 0) }
    }

    private fun pieceWithin(part: Part, parent: Model, planes: List<DoubleArray>, limits: DoubleArray, depth: Int): Boolean {
        require(depth < 32 && ++visits < 100_000) { "Too many components." }
        val model = models.getValue(part.file); val shape = model.objects.getValue(part.id)
        val inner = planes.map { pullBack(it, part.transform, model.unit / parent.unit) }
        if (shape.parts.any { pieceWithin(it, model, inner, limits, depth + 1) }) return true
        val count = shape.pointCount / 3
        val p = shape.points
        // Vertices joined by triangles, or standing in the same spot, are one piece: a tree of each vertex's parent.
        val joined = IntArray(count) { it }
        fun root(v: Int): Int { var at = v; while (joined[at] != at) { joined[at] = joined[joined[at]]; at = joined[at] }; return at }
        fun join(a: Int, b: Int) { joined[root(a)] = root(b) }
        val spots = HashMap<Triple<Float, Float, Float>, Int>()
        for (v in 0 until count) spots.put(Triple(p[v * 3], p[v * 3 + 1], p[v * 3 + 2]), v)?.let { join(v, it) }
        val used = BooleanArray(count)
        for (i in 0 until shape.cornerCount step 3) {
            val a = shape.corners[i]; val b = shape.corners[i + 1]; val c = shape.corners[i + 2]
            join(a, b); join(b, c)
            used[a] = true; used[b] = true; used[c] = true
        }
        val outside = BooleanArray(count)
        for (v in 0 until count) if (used[v] && inner.indices.any { side -> val n = inner[side]; n[0] * p[v * 3] + n[1] * p[v * 3 + 1] + n[2] * p[v * 3 + 2] + n[3] > limits[side] }) outside[root(v)] = true
        return (0 until count).any { used[it] && !outside[root(it)] }
    }

    /** A plane (a, b, c, d) of the coordinates something is placed in, in its own: see [top]. */
    private fun pullBack(plane: DoubleArray, t: DoubleArray, scale: Double): DoubleArray {
        val inner = DoubleArray(4) { row -> (0..2).sumOf { plane[it] * t[row * 3 + it] } }
        for (i in 0..2) inner[i] *= scale
        inner[3] += plane[3]
        return inner
    }

    /** The largest a·x + b·y + c·z + d in [part], with [plane] = (a, b, c, d) in the coordinates it is placed in. */
    private fun top(part: Part, parent: Model, plane: DoubleArray, depth: Int): Double {
        // Parts can hold parts: a file made to hurt could go round in circles or multiply without end.
        require(depth < 32 && ++visits < 100_000) { "Too many components." }
        val model = models.getValue(part.file); val shape = model.objects.getValue(part.id); val t = part.transform
        val inner = pullBack(plane, t, model.unit / parent.unit)
        val own = if (shape.min[0] > shape.max[0]) Double.NEGATIVE_INFINITY else
            inner[3] + (0..2).sumOf { if (inner[it] > 0) inner[it] * shape.max[it] else inner[it] * shape.min[it] }
        return shape.parts.fold(own) { highest, p -> maxOf(highest, top(p, model, inner, depth + 1)) }
    }

    /**
     * The start tags in [wanted] of an XML file. There can be millions of vertices and triangles, and a phone is slow at this:
     * so no objects are made for them, and tags that don't matter are skipped without looking at their attributes.
     */
    private class Tags(private val input: InputStream, private val wanted: Array<String>) {
        private val buffer = ByteArray(1 shl 16)
        private var size = 0
        private var at = 0
        private var text = ByteArray(256)
        private var length = 0
        private val attributes = HashMap<String, String>()
        /** The current tag, without its prefix. */
        var name = ""
            private set
        /** The x, y and z of a vertex. */
        val coordinates = DoubleArray(3)

        operator fun get(attribute: String) = attributes[attribute]

        /** Reads on when the buffer is used up. False at the end of the file. */
        private fun more(): Boolean { if (at == size) { size = maxOf(0, input.read(buffer, 0, buffer.size)); at = 0 }; return size > 0 }
        private fun need(): Int { require(more()) { "The file ends too early." }; return buffer[at++].toInt() }
        private fun isSpace(c: Int) = c == 32 || c == 10 || c == 13 || c == 9
        private fun add(c: Int) {
            if (length == text.size) { require(length < 1 shl 16) { "Too long." }; text = text.copyOf(length * 2) }
            text[length++] = c.toByte()
        }

        /** Goes to the next start tag that matters. False at the end of the file. */
        fun next(): Boolean {
            while (true) {
                if (!skipTo(LESS)) return false
                var c = need()
                when (c) {
                    '!'.code -> { skipDeclaration(); continue }
                    '?'.code, '/'.code -> { require(skipTo(GREATER)); continue }
                }
                length = 0
                while (!isSpace(c) && c != '>'.code && c != '/'.code) { require(c != '<'.code); add(c); c = need() }
                name = known() ?: run { skipTag(c); null } ?: continue
                readAttributes(c)
                return true
            }
        }

        /** Moves past the next [wanted]; false if there is none. */
        private fun skipTo(wanted: Byte): Boolean {
            while (more()) {
                val bytes = buffer; val end = size; var i = at
                while (i < end) if (bytes[i++] == wanted) { at = i; return true }
                at = end
            }
            return false
        }

        /** Moves past the end of a tag. A '>' inside quotes doesn't end it. */
        private fun skipTag(first: Int) {
            if (first == '>'.code) return
            var quote: Byte = 0
            while (true) {
                require(more()) { "The file ends too early." }
                val bytes = buffer; val end = size; var i = at
                while (i < end) {
                    val c = bytes[i++]
                    if (quote != NONE) { if (c == quote) quote = NONE }
                    else if (c == GREATER) { at = i; return }
                    else if (c == DOUBLE || c == SINGLE) quote = c
                    else require(c != LESS)
                }
                at = end
            }
        }

        private fun skipDeclaration() {
            var c = need(); var dashes = 0
            val comment = c == '-'.code && need().also { c = it } == '-'.code
            while (true) {
                c = need()
                if (c == '>'.code && (!comment || dashes >= 2)) return
                dashes = if (c == '-'.code) dashes + 1 else 0
            }
        }

        private fun readAttributes(first: Int) {
            val vertex = name == "vertex"
            if (vertex) coordinates.fill(Double.NaN) else attributes.clear()
            var c = first
            while (true) {
                while (isSpace(c) || c == '/'.code) c = need()
                if (c == '>'.code) return
                length = 0
                while (c != '='.code && !isSpace(c)) { require(c != '>'.code && c != '<'.code); add(c); c = need() }
                while (isSpace(c)) c = need()
                require(c == '='.code)
                val axis = if (vertex && length == 1) text[0] - 'x'.code.toByte() else -1
                val key = if (vertex) "" else String(text, 0, length).substringAfterLast(':')
                do c = need() while (isSpace(c))
                require(c == '"'.code || c == '\''.code)
                val quote = c
                length = 0; c = need()
                while (c != quote) { add(c); c = need() }
                if (axis in 0..2) coordinates[axis] = decimal() else if (!vertex) attributes[key] = String(text, 0, length)
                c = need()
            }
        }

        /** The name in [text] without its prefix if it is one of [wanted]. */
        private fun known(): String? {
            var start = length
            while (start > 0 && text[start - 1] != COLON) start--
            var k = 0
            while (k < wanted.size) {
                val name = wanted[k++]
                if (name.length != length - start) continue
                var i = 0
                while (i < name.length && text[start + i] == name[i].code.toByte()) i++
                if (i == name.length) return name
            }
            return null
        }

        /** The number in [text]. Up to 15 digits with a plain decimal point are read here, anything else by the library. */
        private fun decimal(): Double {
            var i = if (length > 0 && text[0] == '-'.code.toByte()) 1 else 0
            val negative = i == 1
            var digits = 0L; var count = 0; var decimals = -1
            while (i < length) {
                val c = text[i++].toInt()
                if (c == '.'.code && decimals < 0) decimals = 0
                else if (c in '0'.code..'9'.code && count < 15) { digits = digits * 10 + (c - '0'.code); count++; if (decimals >= 0) decimals++ }
                else return String(text, 0, length).trim().toDouble()
            }
            if (count == 0) return String(text, 0, length).toDouble()
            val value = digits / POWERS[maxOf(decimals, 0)]
            return if (negative) -value else value
        }
    }

    private companion object {
        val UP = doubleArrayOf(0.0, 0.0, 1.0, 0.0)
        val DOWN = doubleArrayOf(0.0, 0.0, -1.0, 0.0)
        val KNOWN = arrayOf("vertex", "model", "object", "component", "item")
        val CORNERS = arrayOf("v1", "v2", "v3")
        /** Right, left, back and front, as planes: the largest x, -x, y and -y. */
        val SIDES = listOf(doubleArrayOf(1.0, 0.0, 0.0, 0.0), doubleArrayOf(-1.0, 0.0, 0.0, 0.0), doubleArrayOf(0.0, 1.0, 0.0, 0.0), doubleArrayOf(0.0, -1.0, 0.0, 0.0))
        const val NONE: Byte = 0
        const val LESS = '<'.code.toByte()
        const val GREATER = '>'.code.toByte()
        const val DOUBLE = '"'.code.toByte()
        const val SINGLE = '\''.code.toByte()
        const val COLON = ':'.code.toByte()
        val POWERS = DoubleArray(16).also { it[0] = 1.0; for (i in 1..15) it[i] = it[i - 1] * 10 }
        val UNITS = mapOf("millimeter" to 1.0, "micron" to 0.001, "centimeter" to 10.0, "meter" to 1000.0, "inch" to 25.4, "foot" to 304.8)
    }
}
