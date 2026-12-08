package de.xida.screenshottests

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import java.io.BufferedReader
import java.io.InputStreamReader
import java.security.MessageDigest

private const val EXTRA_EXPECTED_TEXT = "expected_text"
private const val REQUEST_DOCUMENT = 19449

internal fun documentReadResult(expectedText: String, actualText: String?): String {
    if (actualText == null || actualText != expectedText) return "DOCUMENT_READ_FAILED"
    val digest = MessageDigest.getInstance("SHA-256")
        .digest(actualText.toByteArray(Charsets.UTF_8))
        .joinToString("") { byte -> "%02x".format(byte.toInt() and 0xff) }
    return "DOCUMENT_READ_OK:$digest"
}

internal fun documentPickerIntent(): Intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
    addCategory(Intent.CATEGORY_OPENABLE)
    type = "text/plain"
}

class DocumentPickerActivity : Activity() {
    private lateinit var expectedText: String
    private lateinit var result: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        expectedText = intent.getStringExtra(EXTRA_EXPECTED_TEXT).orEmpty()

        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(32, 32, 32, 32)
        }
        result = TextView(this).apply {
            text = "Choose the sample document"
            textSize = 20f
            contentDescription = text
        }
        layout.addView(result, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        layout.addView(Button(this).apply {
            text = "Choose document"
            setOnClickListener { requestDocument() }
        })
        setContentView(layout)
        requestDocument()
    }

    private fun requestDocument() {
        startActivityForResult(documentPickerIntent(), REQUEST_DOCUMENT)
    }

    @Deprecated("Activity result API kept minimal for the isolated test caller")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != REQUEST_DOCUMENT) return
        val uri = if (resultCode == RESULT_OK) data?.data else null
        val actual = uri?.let(::readDocument)
        showResult(documentReadResult(expectedText, actual))
    }

    private fun readDocument(uri: Uri): String? = try {
        contentResolver.openInputStream(uri)?.use { stream ->
            BufferedReader(InputStreamReader(stream, Charsets.UTF_8)).readText()
        }
    } catch (_: Exception) {
        null
    }

    private fun showResult(message: String) {
        result.text = message
        result.contentDescription = message
    }
}
