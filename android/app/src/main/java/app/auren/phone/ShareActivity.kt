package app.auren.phone

import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.util.Base64
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material3.AssistChip
import androidx.compose.material3.AssistChipDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.auren.phone.ui.Au
import app.auren.phone.ui.AurenTheme
import app.auren.phone.ui.Caps
import app.auren.phone.ui.GoldButton
import app.auren.phone.ui.QuietButton
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Share text, a link or an image from any app: ask Auren about it, put it on the PC's clipboard, or open it there. */
class ShareActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        val shared = read(intent)
        setContent { AurenTheme { Sheet(shared, onDone = { finish() }, openApp = ::openApp) } }
    }

    override fun onStart() {
        super.onStart()
        Remote.start()
    }

    override fun onStop() {
        super.onStop()
        Remote.stop()
    }

    private fun openApp() {
        startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP))
    }

    private fun read(i: Intent?): Shared? {
        if (i?.action != Intent.ACTION_SEND) return null
        val type = i.type.orEmpty()
        if (type.startsWith("image/")) {
            val uri = if (Build.VERSION.SDK_INT >= 33) i.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
            else @Suppress("DEPRECATION") i.getParcelableExtra(Intent.EXTRA_STREAM)
            return uri?.let { Shared("image", "", it, type) }
        }
        val text = i.getStringExtra(Intent.EXTRA_TEXT)?.trim().orEmpty()
        if (text.isEmpty()) return null
        val link = Regex("^https?://\\S+$").matches(text)
        return Shared(if (link) "link" else "text", text, null, null)
    }
}

data class Shared(val kind: String, val text: String, val image: Uri?, val mime: String?)

private const val MAX_IMAGE = 14 * 1024 * 1024        // base64 stays under the PC's 20 MB limit
private val NOTE_PRESETS = listOf("Summarize", "Explain", "Translate to English", "Key action items")

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Sheet(shared: Shared?, onDone: () -> Unit, openApp: () -> Unit) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val scope = rememberCoroutineScope()
    var note by rememberSaveable { mutableStateOf("") }
    var working by remember { mutableStateOf<String?>(null) }
    var successLabel by remember { mutableStateOf<String?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    val paired = Remote.store.pc != null
    val ids = rememberSaveable(saver = listSaver<MutableMap<String, String>, String>(
        save = { m -> m.flatMap { listOf(it.key, it.value) } },
        restore = { l -> l.chunked(2).associate { it[0] to it[1] }.toMutableMap() },
    )) { mutableMapOf() }

    fun go(action: String) {
        if (shared == null || working != null || successLabel != null) return
        working = action
        error = null
        scope.launch {
            val data = shared.image?.let { uri ->
                withContext(Dispatchers.IO) {
                    runCatching {
                        ctx.contentResolver.openInputStream(uri)?.use { s ->
                            val out = java.io.ByteArrayOutputStream()
                            val buf = ByteArray(64 * 1024)
                            while (out.size() <= MAX_IMAGE) {
                                val n = s.read(buf)
                                if (n < 0) break
                                out.write(buf, 0, n)
                            }
                            if (out.size() > MAX_IMAGE) null else Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)
                        }
                    }.getOrNull()
                }
            }
            if (shared.image != null && data == null) {
                working = null
                error = "Couldn't read that image, or it's over 14 MB."
                return@launch
            }
            val status = Remote.share(ids.getOrPut(action, Remote::newId), shared.kind, action, shared.text, note, data, shared.mime)
            working = null
            when {
                status == "ok" || status == "in progress" -> {
                    successLabel = when (action) {
                        "ask" -> "Sent to Auren"
                        "clipboard" -> "Copied to PC clipboard"
                        else -> "Opened on PC"
                    }
                    delay(450)
                    if (action == "ask") openApp()
                    onDone()
                }
                status == "busy" -> error = "Auren is busy. Try again when the current turn ends."
                else -> error = status.removePrefix("error: ").replaceFirstChar { it.uppercase() }
            }
        }
    }

    Box(
        Modifier
            .fillMaxSize()
            .background(Color.Black.copy(alpha = 0.6f))
            .clickable(remember { MutableInteractionSource() }, null) { if (working == null) onDone() },
        contentAlignment = Alignment.BottomCenter,
    ) {
        Column(
            Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp))
                .background(Au.Night)
                .border(1.dp, Au.EdgeBright, RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp))
                .clickable(remember { MutableInteractionSource() }, null) {}
                .navigationBarsPadding()
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 14.dp),
        ) {
            // Drag handle
            Box(
                Modifier
                    .align(Alignment.CenterHorizontally)
                    .padding(bottom = 12.dp)
                    .width(38.dp)
                    .height(4.dp)
                    .clip(RoundedCornerShape(2.dp))
                    .background(Au.EdgeBright),
            )

            Caps("Send to Auren", Au.Gold, size = 12)
            when {
                !paired -> {
                    Text("This phone isn't paired with a PC yet.", color = Au.Text, fontSize = 15.sp, modifier = Modifier.padding(top = 10.dp))
                    GoldButton("Open Auren", Modifier.padding(top = 14.dp).fillMaxWidth()) { openApp(); onDone() }
                    return@Column
                }
                shared == null -> {
                    Text("Auren can take text, a link, or an image.", color = Au.Text, fontSize = 15.sp, modifier = Modifier.padding(top = 10.dp))
                    QuietButton("Close", Modifier.padding(top = 14.dp).fillMaxWidth(), onClick = onDone)
                    return@Column
                }
            }

            if (shared.kind == "image" && shared.image != null) {
                SharedImagePreview(shared.image, Modifier.padding(top = 12.dp))
            } else {
                val domain = remember(shared) {
                    if (shared.kind == "link") runCatching { Uri.parse(shared.text).host.orEmpty() }.getOrDefault("") else ""
                }
                Column(
                    Modifier
                        .padding(top = 12.dp)
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(14.dp))
                        .background(Au.Glass)
                        .border(1.dp, Au.Edge, RoundedCornerShape(14.dp))
                        .padding(12.dp),
                ) {
                    if (domain.isNotBlank()) {
                        Caps(domain, Au.Holo, size = 9, modifier = Modifier.padding(bottom = 4.dp))
                    }
                    Text(
                        shared.text,
                        color = if (shared.kind == "link") Au.Holo else Au.Text,
                        fontSize = 14.sp,
                        maxLines = 4,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }

            // Quick note presets
            FlowRow(
                Modifier.padding(top = 10.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                NOTE_PRESETS.forEach { preset ->
                    AssistChip(
                        onClick = { note = preset },
                        enabled = working == null && successLabel == null,
                        label = { Text(preset, color = Au.Dim, fontSize = 12.sp) },
                        shape = RoundedCornerShape(50),
                        colors = AssistChipDefaults.assistChipColors(containerColor = Au.Glass),
                        border = BorderStroke(1.dp, Au.Edge),
                    )
                }
            }

            OutlinedTextField(
                value = note,
                onValueChange = { note = it },
                enabled = working == null && successLabel == null,
                placeholder = { Text("Add instructions for Auren (optional)", color = Au.Muted) },
                modifier = Modifier.fillMaxWidth().padding(top = 6.dp),
                shape = RoundedCornerShape(14.dp),
                maxLines = 3,
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = Au.Gold.copy(alpha = 0.7f),
                    unfocusedBorderColor = Au.Edge,
                    focusedContainerColor = Au.Glass,
                    unfocusedContainerColor = Au.Glass,
                    cursorColor = Au.Gold,
                    focusedTextColor = Au.Text,
                    unfocusedTextColor = Au.Text,
                ),
            )

            error?.let { Text(it, color = Au.Red, fontSize = 13.sp, modifier = Modifier.padding(top = 10.dp)) }

            val buttonsEnabled = working == null && successLabel == null
            GoldButton("Ask Auren", Modifier.fillMaxWidth().padding(top = 14.dp), enabled = buttonsEnabled) { go("ask") }
            Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                QuietButton("PC clipboard", Modifier.weight(1f), enabled = buttonsEnabled) { go("clipboard") }
                QuietButton("Open on PC", Modifier.weight(1f), enabled = buttonsEnabled) { go("open") }
            }

            when {
                successLabel != null -> Row(Modifier.padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Filled.CheckCircle, null, tint = Au.Green, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text(successLabel!!, color = Au.Green, fontSize = 13.5.sp)
                }
                working != null -> Row(Modifier.padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    CircularProgressIndicator(color = Au.Gold, strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(10.dp))
                    Text("Sending to PC…", color = Au.Dim, fontSize = 13.sp)
                }
            }
        }
    }
}

@Composable
private fun SharedImagePreview(uri: Uri, modifier: Modifier = Modifier) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val bmp by produceState<ImageBitmap?>(null, uri) {
        value = withContext(Dispatchers.IO) {
            runCatching {
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                ctx.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
                var sample = 1
                while (bounds.outWidth / sample > 900) sample *= 2
                ctx.contentResolver.openInputStream(uri)?.use {
                    BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = sample })
                }?.asImageBitmap()
            }.getOrNull()
        }
    }
    val b = bmp
    if (b != null) {
        Image(
            b,
            "Shared image",
            modifier = modifier
                .fillMaxWidth()
                .heightIn(max = 180.dp)
                .clip(RoundedCornerShape(14.dp))
                .border(1.dp, Au.Edge, RoundedCornerShape(14.dp)),
            contentScale = ContentScale.Crop,
        )
    } else {
        Box(
            modifier
                .fillMaxWidth()
                .height(80.dp)
                .clip(RoundedCornerShape(14.dp))
                .background(Au.Glass)
                .border(1.dp, Au.Edge, RoundedCornerShape(14.dp)),
            contentAlignment = Alignment.Center,
        ) {
            Text("Image attached", color = Au.Dim, fontSize = 13.sp)
        }
    }
}
