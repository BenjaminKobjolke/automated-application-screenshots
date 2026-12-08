package de.xida.screenshottests

import androidx.test.ext.junit.runners.AndroidJUnit4
import android.content.Intent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class DocumentPickerActivityTest {
    @Test
    fun testRequestsAnOpenableTextDocument() {
        val intent = documentPickerIntent()

        assertEquals(Intent.ACTION_OPEN_DOCUMENT, intent.action)
        assertTrue(intent.hasCategory(Intent.CATEGORY_OPENABLE))
        assertEquals("text/plain", intent.type)
    }

    @Test
    fun testMatchingDocumentContentReportsReadableSuccess() {
        val content = "document-picker-fixture:sample-value"

        assertTrue(documentReadResult(content, content).startsWith("DOCUMENT_READ_OK:"))
    }

    @Test
    fun testDifferentDocumentContentReportsFailure() {
        assertEquals("DOCUMENT_READ_FAILED", documentReadResult("expected", "different"))
    }
}
