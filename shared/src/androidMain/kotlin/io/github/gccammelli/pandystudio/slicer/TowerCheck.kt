package io.github.gccammelli.pandystudio.slicer

import java.io.File
import java.util.zip.ZipFile

/** [TowerLines.check] on a sliced 3MF on disk. The G-code, the largest file in it, is read line by line, never as a whole. */
fun TowerLines.checkFile(sliced: File) {
    try {
        ZipFile(sliced).use { zip ->
            val files = zip.entries().asSequence().filter { needs(it.name) }.associate { entry -> entry.name to zip.getInputStream(entry).use { it.readBytes() } }
            check(files) { name, read -> zip.getEntry(name)?.let { zip.getInputStream(it).bufferedReader().useLines(read) } }
        }
    } catch (e: OutOfMemoryError) {
        throw IllegalStateException("Pandy couldn't check that no object prints where the prime tower does: not enough memory. Slice a smaller plate.", e)
    }
}
