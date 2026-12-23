package io.github.gccammelli.pandystudio.slicer

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** The texts and shapes are what Bambu Studio 02.08.02.61 and 02.09.02.65 and OrcaSlicer 2.5.0 really wrote for such plates. */
class SliceWarningsTest {
    private val floating = "It seems object two has floating regions. Please re-orient the object or enable support generation."
    private val second = "It seems object second has floating regions. Please re-orient the object or enable support generation."
    private fun bambu(warning: String, code: Int = 0) =
        """{"error_string":"Failed slicing the model.","plate_index":1,"return_code":$code,"sliced_plates":[{"id":1,"warning_message":"$warning"}]}"""

    @Test fun readsBothBambuLogFormats() {
        assertEquals(floating, SliceWarnings.fromLog("[2026-12-23 07:28:25.209778] [0x00007f2217390540] [warning] plate 1: found NON_CRITICAL slicing warnings: $floating"))
        assertEquals(floating, SliceWarnings.fromLog("[2026-12-23 07:28:22.624314] [0x00007fe760ec6600] [warning] [BambuStudio.cpp:8177 run] plate 1: found NON_CRITICAL slicing warnings: $floating"))
        assertEquals("Too fast.", SliceWarnings.fromLog("[t] [0x0] [warning] got warnings: Too fast."))
    }

    @Test fun ignoresTheSlicersOtherLogLines() {
        for (line in listOf("", "[t] [0x0] [warning] no filament colors found in projects", "[t] [0x0] [warning] tree support default to organic support", "got warnings: "))
            assertNull(SliceWarnings.fromLog(line), line)
    }

    @Test fun everyObjectIsNamedOnceThoughBambusResultKeepsOnlyTheLast() {
        assertEquals(listOf(second, floating), SliceWarnings.collect(bambu(floating), listOf(second, floating)))
        assertEquals(listOf(floating), SliceWarnings.collect(bambu(floating), emptyList()), "the result alone still warns")
    }

    @Test fun orcaListsItsWarningsInTheResult() {
        val result = """{"return_code":0,"sliced_plates":[{"id":1,"warning_message":"$floating"}],"warnings":[
            {"class":"slicing_warning_non_critical","plate_id":1,"text":"$second"},{"class":"slicing_warning_non_critical","plate_id":1,"text":"$floating"}]}"""
        assertEquals(listOf(second, floating), SliceWarnings.collect(result, emptyList()))
    }

    @Test fun aCleanOrUnreadableResultHasNone() {
        for (r in listOf(null, "", "not json", "[]", """{"sliced_plates":3,"warnings":{}}""", bambu("")))
            assertEquals(emptyList(), SliceWarnings.collect(r, emptyList()), r)
    }

    @Test fun aRefusedPlateGivesItsOwnReason() {
        val gap = "Object can't be printed for empty layer between 10 and 14.2."
        val orcaGap = "The object has empty layers between 10 and 14.2 and can’t be printed."
        for (reason in listOf(gap, orcaGap)) assertEquals(SliceOutcome(-100, reason), SliceOutcome.parse(bambu(reason, -100)))
        assertEquals(SliceOutcome(-100, "Failed slicing the model."), SliceOutcome.parse(bambu("", -100)))
        assertEquals(SliceOutcome(0, "Failed slicing the model."), SliceOutcome.parse(bambu(gap)), "a good slice keeps its result")
    }

    @Test fun aWarningIsNeverGivenAsTheReasonOfAnotherFailure() {
        // G-code paths in conflict, found after the plate was sliced with a warning.
        assertEquals(SliceOutcome(-101, "Failed slicing the model."), SliceOutcome.parse(bambu(floating, -101)))
        // Plate 1 was sliced with a warning; plate 2 failed without a message of its own.
        val second = """{"error_string":"Failed.","plate_index":2,"return_code":-100,"sliced_plates":[{"id":1,"warning_message":"$floating"}]}"""
        assertEquals(SliceOutcome(-100, "Failed."), SliceOutcome.parse(second))
    }

    @Test fun manyOrLongWarningsStayBounded() {
        val many = SliceWarnings.collect(null, List(50) { "$it " + "x".repeat(2000) })
        assertEquals(20, many.size); assertEquals(500, many.maxOf { it.length })
    }

    @Test fun noWarningsIsOnlyClaimedWhenTheyCouldBeSeen() {
        assertEquals(emptyList(), SliceWarnings.known(EngineKind.BAMBU, emptyList(), logRead = true))
        assertNull(SliceWarnings.known(EngineKind.BAMBU, emptyList(), logRead = false))
        assertEquals(listOf(floating), SliceWarnings.known(EngineKind.BAMBU, listOf(floating), logRead = false), "what was seen is still shown")
        assertEquals(emptyList(), SliceWarnings.known(EngineKind.ORCA, emptyList(), logRead = false), "its result.json has them all")
    }

    @Test fun onlyBambuNeedsAskingToLogThem() {
        assertEquals(listOf("--debug", "2"), SliceWarnings.arguments(EngineKind.BAMBU))
        assertEquals(emptyList(), SliceWarnings.arguments(EngineKind.ORCA))
    }
}
