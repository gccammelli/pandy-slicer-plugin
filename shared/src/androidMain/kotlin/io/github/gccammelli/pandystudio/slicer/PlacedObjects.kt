package io.github.gccammelli.pandystudio.slicer

import java.io.InputStream
import java.util.zip.ZipInputStream

/**
 * What stands on an editor plate: how many objects, and the plate's highest point in mm above the bed (null when the file
 * doesn't say it in a way this understands). Read in one pass, without unpacking the model into memory: it can be hundreds of MB.
 * Only for the plain 3MF Pandy's editor writes (ThreeMf.writePlain). Projects by others, which server mode slices, may
 * have comments or items that aren't to be printed, and never come here.
 */
data class PlacedObjects(val count: Int, val height: Double?) {
    companion object {
        private const val MODEL = "3D/3dmodel.model"

        fun read(model3mf: ByteArray): PlacedObjects = ZipInputStream(model3mf.inputStream()).use { zip ->
            val heights = ModelHeights()
            var readable = true
            var count: Int? = null
            for (entry in generateSequence { zip.nextEntry }) {
                if (!entry.name.endsWith(".model")) continue
                val items = ItemCounter(zip)
                // A height that can't be read doesn't stop the slice, and the items are counted all the same.
                if (readable) readable = runCatching { heights.read(entry.name, items) }.isSuccess
                if (entry.name == MODEL && count == null) count = items.finish()
            }
            requireNotNull(count) { "The model file has no plate." }
            require(count > 0) { "The plate has no objects." }
            PlacedObjects(count, if (readable) runCatching { heights.highest(MODEL) }.getOrNull() else null)
        }
    }

    /** Counts the build items in what is read through it. */
    private class ItemCounter(private val source: InputStream) : InputStream() {
        private var count = 0
        private var matched = 0
        override fun read(): Int { val one = ByteArray(1); return if (read(one, 0, 1) < 0) -1 else one[0].toInt() and 0xff }
        override fun read(b: ByteArray, off: Int, len: Int): Int {
            val n = source.read(b, off, len)
            for (i in off until off + n) {
                // '<' only starts the tag, so a failed match can begin again only at this very byte.
                matched = if (b[i] == ITEM[matched]) matched + 1 else if (b[i] == ITEM[0]) 1 else 0
                if (matched == ITEM.size) { count++; matched = 0 }
            }
            return n
        }
        fun finish(): Int { val rest = ByteArray(1 shl 16); while (read(rest, 0, rest.size) >= 0) { /* only counting */ }; return count }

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
internal class ModelHeights {
    private class Shape {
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
        val xml = Tags(input)
        var model: Model? = null
        var shape: Shape? = null
        while (xml.next()) when {
            xml.isTag("vertex") -> { val s = requireNotNull(shape); for (axis in 0..2) { val v = xml.coordinates[axis]; require(v.isFinite()); if (v < s.min[axis]) s.min[axis] = v; if (v > s.max[axis]) s.max[axis] = v } }
            xml.isTag("model") -> model = Model(UNITS.getValue(xml["unit"] ?: "millimeter")).also { models[name] = it }
            xml.isTag("object") -> shape = Shape().also { requireNotNull(model).objects[requireNotNull(xml["id"])] = it }
            xml.isTag("component") -> requireNotNull(shape).parts += part(name, xml)
            xml.isTag("item") -> requireNotNull(model).items += part(name, xml)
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

    /** The largest a·x + b·y + c·z + d in [part], with [plane] = (a, b, c, d) in the coordinates it is placed in. */
    private fun top(part: Part, parent: Model, plane: DoubleArray, depth: Int): Double {
        // Parts can hold parts: a file made to hurt could go round in circles or multiply without end.
        require(depth < 32 && ++visits < 100_000) { "Too many components." }
        val model = models.getValue(part.file); val shape = model.objects.getValue(part.id); val t = part.transform
        val scale = model.unit / parent.unit
        val inner = DoubleArray(4) { row -> (0..2).sumOf { plane[it] * t[row * 3 + it] } }
        for (i in 0..2) inner[i] *= scale
        inner[3] += plane[3]
        val own = if (shape.min[0] > shape.max[0]) Double.NEGATIVE_INFINITY else
            inner[3] + (0..2).sumOf { if (inner[it] > 0) inner[it] * shape.max[it] else inner[it] * shape.min[it] }
        return shape.parts.fold(own) { highest, p -> maxOf(highest, top(p, model, inner, depth + 1)) }
    }

    /** The start tags of an XML file, read byte by byte. It makes no objects for a vertex or a triangle: there can be millions. */
    private class Tags(private val input: InputStream) {
        private val buffer = ByteArray(1 shl 16)
        private var size = 0
        private var at = 0
        private var text = ByteArray(256)
        private var length = 0
        private var name = ""
        private val attributes = HashMap<String, String>()
        /** The x, y and z of a vertex. */
        val coordinates = DoubleArray(3)

        fun isTag(tag: String) = name == tag
        operator fun get(attribute: String) = attributes[attribute]

        private fun byte(): Int {
            if (at == size) { size = input.read(buffer, 0, buffer.size); at = 0; if (size <= 0) { size = 0; return -1 } }
            return buffer[at++].toInt()
        }
        private fun need(): Int = byte().also { require(it >= 0 || size > 0) { "The file ends too early." } }
        private fun isSpace(c: Int) = c == 32 || c == 10 || c == 13 || c == 9
        private fun add(c: Int) {
            if (length == text.size) { require(length < 1 shl 16) { "Too long." }; text = text.copyOf(length * 2) }
            text[length++] = c.toByte()
        }

        /** Goes to the next start tag. False at the end of the file. */
        fun next(): Boolean {
            while (true) {
                var c = byte()
                while (c != '<'.code) { if (c < 0 && size == 0) return false; c = byte() }
                c = need()
                when (c) {
                    '!'.code -> { skipDeclaration(); continue }
                    '?'.code, '/'.code -> { while (c != '>'.code) c = need(); continue }
                }
                length = 0
                while (!isSpace(c) && c != '>'.code && c != '/'.code) { require(c != '<'.code); add(c); c = need() }
                name = known(':')
                readAttributes(c)
                return true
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
            attributes.clear(); coordinates.fill(Double.NaN)
            val vertex = name == "vertex"; val skipped = name.isEmpty()
            var c = first
            while (true) {
                while (isSpace(c) || c == '/'.code) c = need()
                if (c == '>'.code) return
                length = 0
                while (c != '='.code && !isSpace(c)) { require(c != '>'.code && c != '<'.code); add(c); c = need() }
                while (isSpace(c)) c = need()
                require(c == '='.code)
                val axis = if (vertex && length == 1) text[0] - 'x'.code.toByte() else -1
                val key = if (vertex || skipped) "" else String(text, 0, length).substringAfterLast(':')
                do c = need() while (isSpace(c))
                require(c == '"'.code || c == '\''.code)
                val quote = c
                length = 0; c = need()
                while (c != quote) { add(c); c = need() }
                if (axis in 0..2) coordinates[axis] = decimal() else if (!vertex && !skipped) attributes[key] = String(text, 0, length)
                c = need()
            }
        }

        /** The name in [text] without its prefix if it is one of [KNOWN], else "". */
        private fun known(prefixEnd: Char): String {
            var start = length
            while (start > 0 && text[start - 1] != prefixEnd.code.toByte()) start--
            for (k in KNOWN) if (k.length == length - start && k.indices.all { text[start + it] == k[it].code.toByte() }) return k
            return ""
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
        val KNOWN = listOf("vertex", "model", "object", "component", "item")
        val POWERS = DoubleArray(16).also { it[0] = 1.0; for (i in 1..15) it[i] = it[i - 1] * 10 }
        val UNITS = mapOf("millimeter" to 1.0, "micron" to 0.001, "centimeter" to 10.0, "meter" to 1000.0, "inch" to 25.4, "foot" to 304.8)
    }
}
