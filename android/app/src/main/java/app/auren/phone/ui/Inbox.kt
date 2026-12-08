package app.auren.phone.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.text.format.DateUtils
import android.text.format.Formatter
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import app.auren.phone.InboxItem
import app.auren.phone.LinkKind
import app.auren.phone.Remote
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

private val FILTERS = listOf(
    "all" to "All",
    "text" to "Text",
    "link" to "Links",
    "image" to "Images",
    "file" to "Files",
)

/** What Auren sent to the phone ("send this to my phone"): searchable, filterable, with quick PC/phone actions. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun InboxScreen(onBack: () -> Unit, onAskAbout: (String) -> Unit) {
    val items by Remote.inbox.collectAsStateWithLifecycle()
    val link by Remote.link.collectAsStateWithLifecycle()
    val connected = link.kind == LinkKind.CONNECTED
    LaunchedEffect(items.firstOrNull()?.id) { Remote.inboxSeen() }

    var query by remember { mutableStateOf("") }
    var filter by remember { mutableStateOf("all") }
    var showClearDialog by remember { mutableStateOf(false) }

    val filtered = remember(items, query, filter) {
        val q = query.trim().lowercase()
        items.filter { item ->
            (filter == "all" || item.kind == filter) &&
                (q.isEmpty() ||
                    item.title.lowercase().contains(q) ||
                    item.text.lowercase().contains(q) ||
                    item.url.lowercase().contains(q) ||
                    item.file?.name?.lowercase()?.contains(q) == true)
        }
    }

    Column(Modifier.fillMaxSize()) {
        // Clean flat matte top bar matching Home
        Column(Modifier.fillMaxWidth().background(Au.Glass)) {
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 4.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onBack) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Au.Text)
                }
                Column(Modifier.weight(1f).padding(start = 4.dp)) {
                    Text("Inbox", color = Au.Text, fontSize = 16.5.sp, fontWeight = FontWeight.Medium)
                    Text(
                        if (items.isEmpty()) "Nothing saved yet" else "${items.size} ${if (items.size == 1) "item" else "items"}",
                        color = Au.Muted,
                        fontSize = 12.sp,
                    )
                }
                IconButton(
                    onClick = {
                        if (Remote.syncInbox()) Remote.say("Syncing inbox…") else Remote.say("PC offline")
                    },
                    enabled = connected,
                ) {
                    Icon(Icons.Filled.Refresh, "Sync inbox", tint = if (connected) Au.Text else Au.Faint)
                }
                if (items.isNotEmpty()) {
                    IconButton(onClick = { showClearDialog = true }) {
                        Icon(Icons.Filled.Delete, "Clear inbox", tint = Au.Red.copy(alpha = 0.85f))
                    }
                }
            }
            HorizontalDivider(thickness = 0.5.dp, color = Au.Edge)
        }

        if (items.isEmpty()) {
            Box(Modifier.fillMaxSize().padding(32.dp), contentAlignment = Alignment.Center) {
                Text(
                    "Nothing here yet.\nAsk Auren to send a link, snippet, screenshot, or file to your phone.",
                    color = Au.Muted,
                    fontSize = 14.sp,
                    lineHeight = 20.sp,
                    textAlign = TextAlign.Center,
                )
            }
            return
        }

        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                placeholder = { Text("Search inbox…", color = Au.Muted, fontSize = 14.sp) },
                leadingIcon = { Icon(Icons.Filled.Search, null, tint = Au.Muted, modifier = Modifier.size(18.dp)) },
                trailingIcon = if (query.isNotEmpty()) {
                    {
                        IconButton(onClick = { query = "" }) {
                            Icon(Icons.Filled.Close, "Clear search", tint = Au.Dim, modifier = Modifier.size(18.dp))
                        }
                    }
                } else null,
                singleLine = true,
                shape = RoundedCornerShape(24.dp),
                modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = Au.EdgeBright,
                    unfocusedBorderColor = Color.Transparent,
                    focusedContainerColor = Au.Raised,
                    unfocusedContainerColor = Au.Raised,
                    cursorColor = Au.Accent,
                    focusedTextColor = Au.Text,
                    unfocusedTextColor = Au.Text,
                ),
            )

            FlowRow(
                Modifier.padding(top = 10.dp, bottom = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                FILTERS.forEach { (key, label) ->
                    val count = if (key == "all") items.size else items.count { it.kind == key }
                    if (key == "all" || count > 0) {
                        FilterPill("$label ($count)", selected = filter == key) { filter = key }
                    }
                }
            }
        }

        if (filtered.isEmpty()) {
            Box(Modifier.fillMaxSize().padding(32.dp), contentAlignment = Alignment.Center) {
                Text("No matching items.", color = Au.Muted, fontSize = 14.sp)
            }
        } else if (filter == "image") {
            val rows = remember(filtered) { filtered.chunked(2) }
            LazyColumn(
                Modifier.fillMaxSize(),
                contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                items(rows, key = { pair -> pair.joinToString("-") { it.id.toString() } }) { pair ->
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        pair.forEach { item ->
                            ImageTile(item, Modifier.weight(1f))
                        }
                        if (pair.size == 1) Spacer(Modifier.weight(1f))
                    }
                }
                item { Spacer(Modifier.height(20.dp)) }
            }
        } else {
            LazyColumn(
                Modifier.fillMaxSize(),
                contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                items(filtered, key = { it.id }) { item ->
                    InboxCard(item, connected = connected, onAskAbout = onAskAbout)
                }
                item {
                    Text(
                        "Removing items here keeps the PC's own copy.",
                        color = Au.Muted,
                        fontSize = 12.sp,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.fillMaxWidth().padding(top = 6.dp, bottom = 24.dp),
                    )
                }
            }
        }
    }

    if (showClearDialog) {
        AlertDialog(
            onDismissRequest = { showClearDialog = false },
            containerColor = Au.Overlay,
            title = { Text("Clear inbox on this phone?", color = Au.Text) },
            text = { Text("This removes all saved items from your phone. Your PC keeps its own copy.", color = Au.Dim) },
            confirmButton = {
                TextButton(onClick = {
                    showClearDialog = false
                    Remote.clearInbox()
                    Remote.say("Inbox cleared")
                }) {
                    Caps("Clear all", Au.Red, size = 11)
                }
            },
            dismissButton = {
                TextButton(onClick = { showClearDialog = false }) {
                    Caps("Cancel", Au.Dim, size = 11)
                }
            },
        )
    }
}

@Composable
private fun ImageTile(item: InboxItem, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }

    GlassCard(
        modifier = modifier
            .clip(RoundedCornerShape(14.dp))
            .clickable {
                if (busy) return@clickable
                busy = true
                scope.launch {
                    val f = Remote.download(item)
                    busy = false
                    if (f == null) Remote.say("Couldn't fetch it from the PC") else openFile(ctx, f, item)
                }
            },
        padding = PaddingValues(6.dp),
    ) {
        Thumbnail(item, Modifier.fillMaxWidth().aspectRatio(1f), fillCrop = true)
        if (item.title.isNotBlank()) {
            Text(
                item.title,
                color = Au.Dim,
                fontSize = 12.sp,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(top = 6.dp, start = 4.dp, end = 4.dp),
            )
        }
    }
}

@Composable
private fun InboxCard(item: InboxItem, connected: Boolean, onAskAbout: (String) -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var expanded by remember { mutableStateOf(false) }

    fun withFile(then: (File) -> Unit) {
        if (busy) return
        busy = true
        scope.launch {
            val f = Remote.download(item)
            busy = false
            if (f == null) Remote.say("Couldn't fetch it from the PC") else then(f)
        }
    }

    GlassCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Caps(item.kind, Au.Muted, size = 9)
            Spacer(Modifier.width(8.dp))
            Text(
                DateUtils.getRelativeTimeSpanString((item.at * 1000).toLong()).toString(),
                color = Au.Muted,
                fontSize = 11.sp,
                modifier = Modifier.weight(1f),
            )
            IconButton(
                onClick = { Remote.removeInboxItem(item.id) },
                modifier = Modifier.size(28.dp),
            ) {
                Icon(Icons.Filled.Close, "Remove from phone", tint = Au.Muted, modifier = Modifier.size(16.dp))
            }
        }

        if (item.title.isNotBlank()) {
            Text(
                item.title,
                color = Au.Text,
                fontSize = 15.5.sp,
                fontWeight = FontWeight.Medium,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(top = 6.dp),
            )
        }

        when (item.kind) {
            "text" -> {
                Text(
                    item.text,
                    color = Au.Dim,
                    fontSize = 14.sp,
                    lineHeight = 20.sp,
                    maxLines = if (expanded) 80 else 6,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier
                        .padding(top = 6.dp)
                        .clickable { expanded = !expanded },
                )
            }
            "link" -> {
                val host = remember(item.url) { runCatching { Uri.parse(item.url).host.orEmpty() }.getOrDefault("") }
                Column(
                    Modifier
                        .fillMaxWidth()
                        .padding(top = 8.dp)
                        .clip(RoundedCornerShape(14.dp))
                        .background(Au.Holo.copy(alpha = 0.07f))
                        .clickable { open(ctx, Uri.parse(item.url)) }
                        .semantics { role = Role.Button; onClick(label = "Open link") { open(ctx, Uri.parse(item.url)); true } }
                        .padding(10.dp),
                ) {
                    if (host.isNotBlank()) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Caps(host, Au.Holo, size = 9, modifier = Modifier.weight(1f))
                            Icon(AuIcons.OpenExternal, null, tint = Au.Holo, modifier = Modifier.size(14.dp))
                        }
                    }
                    Text(
                        item.url,
                        color = Au.Dim,
                        fontSize = 12.5.sp,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(top = if (host.isNotBlank()) 3.dp else 0.dp),
                    )
                }
            }
            "image" -> Thumbnail(
                item,
                Modifier
                    .padding(top = 8.dp)
                    .fillMaxWidth()
                    .heightIn(min = 120.dp, max = 300.dp)
                    .clickable { withFile { openFile(ctx, it, item) } }
                    .semantics { role = Role.Button; onClick(label = "Open image") { withFile { openFile(ctx, it, item) }; true } },
            )
            "file" -> item.file?.let {
                Text(
                    "${it.name} · ${Formatter.formatShortFileSize(ctx, it.size)}",
                    color = Au.Dim,
                    fontSize = 13.sp,
                    modifier = Modifier.padding(top = 6.dp),
                )
            }
        }

        Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            when (item.kind) {
                "text" -> {
                    InboxAction("Copy") { copy(ctx, item.text) }
                    if (connected) InboxAction("Ask Auren") { onAskAbout("About this:\n${item.text}") }
                }
                "link" -> {
                    InboxAction("Open") { open(ctx, Uri.parse(item.url)) }
                    InboxAction("Copy") { copy(ctx, item.url) }
                    if (connected) {
                        InboxAction("On PC") {
                            scope.launch {
                                val res = Remote.share(Remote.newId(), "link", "open", item.url, "")
                                Remote.say(if (res == "ok") "Opened on PC" else res.removePrefix("error: "))
                            }
                        }
                        InboxAction("Ask") { onAskAbout("Open and summarize ${item.url}") }
                    }
                }
                else -> {
                    InboxAction(if (busy) "Fetching…" else "Open") { withFile { openFile(ctx, it, item) } }
                    InboxAction("Share") { withFile { shareFile(ctx, it, item) } }
                }
            }
        }
    }
}

@Composable
private fun InboxAction(label: String, onClick: () -> Unit) {
    TextButton(onClick = onClick, contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp)) {
        Caps(label, Au.Text, size = 10)
    }
}

@Composable
private fun Thumbnail(item: InboxItem, modifier: Modifier, fillCrop: Boolean = false) {
    val bmp by produceState<ImageBitmap?>(null, item.id) {
        val f = Remote.download(item) ?: return@produceState
        value = withContext(Dispatchers.IO) {
            runCatching {
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeFile(f.path, bounds)
                var sample = 1
                while (bounds.outWidth / sample > 1200) sample *= 2
                BitmapFactory.decodeFile(f.path, BitmapFactory.Options().apply { inSampleSize = sample })?.asImageBitmap()
            }.getOrNull()
        }
    }
    val b = bmp
    if (b == null) {
        Box(modifier.clip(RoundedCornerShape(10.dp)).background(Au.Raised))
    } else {
        Image(
            b,
            item.title.ifBlank { "Image from PC" },
            modifier = modifier.clip(RoundedCornerShape(10.dp)),
            contentScale = if (fillCrop) ContentScale.Crop else ContentScale.Fit,
        )
    }
}

private fun copy(ctx: Context, text: String) {
    ctx.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("Auren", text))
    Remote.say("Copied")
}

private fun open(ctx: Context, uri: Uri) {
    runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
        .onFailure { Remote.say("Nothing on this phone opens that") }
}

private fun uriOf(ctx: Context, f: File): Uri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.files", f)

private fun openFile(ctx: Context, f: File, item: InboxItem) {
    val i = Intent(Intent.ACTION_VIEW).setDataAndType(uriOf(ctx, f), item.file?.mime ?: "*/*")
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    runCatching { ctx.startActivity(Intent.createChooser(i, item.title.ifBlank { "Open" })) }
        .onFailure { Remote.say("Nothing on this phone opens that") }
}

private fun shareFile(ctx: Context, f: File, item: InboxItem) {
    val i = Intent(Intent.ACTION_SEND).setType(item.file?.mime ?: "*/*").putExtra(Intent.EXTRA_STREAM, uriOf(ctx, f))
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    runCatching { ctx.startActivity(Intent.createChooser(i, "Share")) }
}
