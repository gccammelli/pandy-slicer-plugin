package io.github.gccammelli.pandystudio.slicer

import java.util.zip.ZipInputStream

/**
 * Counts the objects standing on an editor plate, without unpacking its model into memory: it can be hundreds of MB.
 * Only for the plain 3MF Pandy's editor writes (ThreeMf.writePlain). Projects by others, which server mode slices, may
 * have comments or items that aren't to be printed, and never come here.
 */
object PlacedObjects {
    private const val MODEL = "3D/3dmodel.model"
    /** A build item's tag. Nothing else in Pandy's plain 3MF can hold it: names are escaped. */
    private val ITEM = "<item ".encodeToByteArray()

    fun count(model3mf: ByteArray): Int = ZipInputStream(model3mf.inputStream()).use { zip ->
        requireNotNull(generateSequence { zip.nextEntry }.firstOrNull { it.name == MODEL }) { "The model file has no plate." }
        val buffer = ByteArray(1 shl 16)
        var count = 0; var matched = 0
        while (true) {
            val n = zip.read(buffer)
            if (n < 0) break
            for (i in 0 until n) {
                // '<' only starts the tag, so a failed match can begin again only at this very byte.
                matched = if (buffer[i] == ITEM[matched]) matched + 1 else if (buffer[i] == ITEM[0]) 1 else 0
                if (matched == ITEM.size) { count++; matched = 0 }
            }
        }
        require(count > 0) { "The plate has no objects." }
        count
    }
}
