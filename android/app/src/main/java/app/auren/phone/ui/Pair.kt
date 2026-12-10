package app.auren.phone.ui

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LocalLifecycleOwner
import app.auren.phone.Pairing
import app.auren.phone.Remote
import com.google.mlkit.vision.barcode.BarcodeScannerOptions
import com.google.mlkit.vision.barcode.BarcodeScanning
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.common.InputImage
import kotlinx.coroutines.launch
import java.util.concurrent.Executors

/**
 * Pairing: numbered setup, QR scanner with viewfinder & torch, and collapsible manual link input.
 */
@Composable
fun PairScreen(prefill: String?, onPaired: () -> Unit, onBack: (() -> Unit)?) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var text by rememberSaveable { mutableStateOf(prefill.orEmpty()) }
    var error by remember { mutableStateOf<String?>(null) }
    var working by remember { mutableStateOf(false) }
    var camera by remember {
        mutableStateOf(ContextCompat.checkSelfPermission(ctx, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
    }
    var scanning by rememberSaveable { mutableStateOf(prefill == null) }
    var pasteOpen by rememberSaveable { mutableStateOf(prefill != null) }
    var torch by remember { mutableStateOf(false) }
    LaunchedEffect(prefill) {
        if (!prefill.isNullOrBlank()) {
            text = prefill
            pasteOpen = true
            scanning = false
            error = null
        }
    }
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { camera = it }

    fun pair(raw: String) {
        if (working) return
        val p = Pairing.parse(raw)
        if (p == null) {
            error = "That isn't an Auren pairing code. Run `auren phone pair` on your PC and scan its code."
            pasteOpen = true
            return
        }
        working = true
        error = null
        scope.launch {
            val why = Remote.pair(p)
            working = false
            if (why == null) onPaired()
            else {
                error = why
                pasteOpen = true
            }
        }
    }

    Column(
        Modifier
            .fillMaxSize()
            .imePadding()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 18.dp, vertical = 10.dp),
    ) {
        if (onBack != null) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = Au.Text)
            }
        }
        // Meet Auren: clean centered mascot without glowing neon pad.
        Column(Modifier.fillMaxWidth().padding(top = if (onBack != null) 0.dp else 18.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Box(Modifier.size(width = 200.dp, height = 160.dp), contentAlignment = Alignment.Center) {
                Visor(Mood.IDLE, 0f, Modifier.fillMaxSize())
            }
            Caps("Pair with PC", Au.Gold, size = 11)
            Text(
                "Meet Auren on your phone",
                style = MaterialTheme.typography.displaySmall,
                textAlign = TextAlign.Center,
                modifier = Modifier.padding(top = 6.dp),
            )
            Text(
                "Same Wi-Fi or Tailscale. Takes about ten seconds.",
                color = Au.Dim,
                fontSize = 14.sp,
                textAlign = TextAlign.Center,
                modifier = Modifier.padding(top = 4.dp),
            )
        }

        Spacer(Modifier.height(20.dp))

        // Numbered steps + copyable command
        GlassCard(background = Au.Raised) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                StepBadge("1")
                Text("Run on your PC", color = Au.Text, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(start = 10.dp))
            }
            Row(
                Modifier
                    .padding(top = 10.dp)
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(14.dp))
                    .background(Au.Abyss.copy(alpha = 0.7f))
                    .padding(start = 14.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("$ ", color = Au.Faint, fontFamily = FontFamily.Monospace, fontSize = 14.sp)
                Text(
                    "auren phone pair",
                    color = Au.Gold,
                    fontFamily = FontFamily.Monospace,
                    fontSize = 14.sp,
                    modifier = Modifier.weight(1f),
                )
                IconButton(
                    onClick = {
                        ctx.getSystemService(ClipboardManager::class.java)
                            ?.setPrimaryClip(ClipData.newPlainText("Auren command", "auren phone pair"))
                        Remote.say("Copied command")
                    },
                    modifier = Modifier.size(36.dp),
                ) {
                    Icon(AuIcons.Copy, "Copy command", tint = Au.Dim, modifier = Modifier.size(16.dp))
                }
            }
            Row(Modifier.padding(top = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                StepBadge("2")
                Text(
                    "Scan the QR code (or open the Bar panel → Phone)",
                    color = Au.Text,
                    fontSize = 14.sp,
                    modifier = Modifier.padding(start = 10.dp),
                )
            }
        }

        Section("Scan QR")
        when {
            !scanning -> QuietButton("Open QR camera", Modifier.fillMaxWidth()) { scanning = true }
            !camera -> GlassCard {
                Text("Camera access is only used to scan your PC's pairing QR code.", color = Au.Dim, fontSize = 13.5.sp)
                GoldButton("Allow camera", Modifier.padding(top = 10.dp)) { ask.launch(Manifest.permission.CAMERA) }
            }
            else -> Box(
                Modifier
                    .fillMaxWidth()
                    .aspectRatio(1.1f)
                    .clip(RoundedCornerShape(24.dp))
                    .border(1.dp, Au.Gold.copy(alpha = 0.55f), RoundedCornerShape(24.dp)),
            ) {
                QrScanner(Modifier.fillMaxSize(), torch = torch) { found ->
                    if (!working && Pairing.parse(found) != null) {
                        text = found
                        scanning = false
                        pair(found)
                    }
                }
                ViewfinderOverlay(Modifier.fillMaxSize())
                Surface(
                    onClick = { torch = !torch },
                    shape = CircleShape,
                    color = Au.Night.copy(alpha = 0.72f),
                    modifier = Modifier.align(Alignment.TopEnd).padding(12.dp).size(42.dp),
                ) {
                    Box(contentAlignment = Alignment.Center) {
                        Icon(
                            AuIcons.Torch,
                            "Toggle torch",
                            tint = if (torch) Au.Gold else Au.Dim,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                }
                if (working) {
                    Box(
                        Modifier.fillMaxSize().background(Au.Night.copy(alpha = 0.78f)),
                        contentAlignment = Alignment.Center,
                    ) {
                        Column(horizontalAlignment = Alignment.CenterHorizontally) {
                            CircularProgressIndicator(color = Au.Gold, strokeWidth = 2.5.dp)
                            Spacer(Modifier.height(10.dp))
                            Caps("Pairing with PC…", Au.Gold, size = 10)
                        }
                    }
                }
            }
        }

        Spacer(Modifier.height(14.dp))
        Row(
            Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(10.dp))
                .clickable { pasteOpen = !pasteOpen }
                .padding(vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                if (pasteOpen) Icons.Filled.KeyboardArrowDown else Icons.AutoMirrored.Filled.KeyboardArrowRight,
                null,
                tint = Au.Muted,
                modifier = Modifier.size(18.dp),
            )
            Caps("3 · Or paste pairing link manually", Au.Muted, size = 10, modifier = Modifier.padding(start = 6.dp))
        }

        AnimatedVisibility(visible = pasteOpen) {
            Column {
                OutlinedTextField(
                    value = text,
                    onValueChange = { text = it; error = null },
                    placeholder = { Text("auren://pair?…", color = Au.Muted) },
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(14.dp),
                    maxLines = 3,
                    textStyle = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 13.sp, color = Au.Text),
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = Au.Gold.copy(alpha = 0.7f),
                        unfocusedBorderColor = Color.Transparent,
                        focusedContainerColor = Au.Glass,
                        unfocusedContainerColor = Au.Glass,
                        cursorColor = Au.Gold,
                    ),
                )
                error?.let {
                    Text(it, color = Au.Red, fontSize = 13.sp, lineHeight = 18.sp, modifier = Modifier.padding(top = 8.dp))
                }
                Row(
                    Modifier.padding(top = 12.dp),
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    GoldButton("Pair", enabled = text.isNotBlank() && !working) { pair(text) }
                    if (working) CircularProgressIndicator(color = Au.Gold, strokeWidth = 2.dp, modifier = Modifier.size(22.dp))
                }
            }
        }

        if (!pasteOpen && error != null) {
            Text(error!!, color = Au.Red, fontSize = 13.sp, lineHeight = 18.sp, modifier = Modifier.padding(top = 8.dp))
        }

        Spacer(Modifier.height(24.dp))
    }
}

@Composable
private fun StepBadge(n: String) {
    Box(
        Modifier
            .size(24.dp)
            .clip(CircleShape)
            .background(Brush.verticalGradient(listOf(Au.Led, Au.GoldDeep))),
        contentAlignment = Alignment.Center,
    ) {
        Text(n, color = Au.Ink, fontWeight = FontWeight.Bold, fontSize = 12.sp)
    }
}

@Composable
private fun ViewfinderOverlay(modifier: Modifier = Modifier) {
    Canvas(modifier) {
        val pad = size.minDimension * 0.18f
        val left = pad
        val top = pad
        val right = size.width - pad
        val bottom = size.height - pad
        val len = 26.dp.toPx()
        val stroke = 3.dp.toPx()
        val c = Au.Gold
        // Top-left
        drawLine(c, Offset(left, top), Offset(left + len, top), stroke, StrokeCap.Round)
        drawLine(c, Offset(left, top), Offset(left, top + len), stroke, StrokeCap.Round)
        // Top-right
        drawLine(c, Offset(right, top), Offset(right - len, top), stroke, StrokeCap.Round)
        drawLine(c, Offset(right, top), Offset(right, top + len), stroke, StrokeCap.Round)
        // Bottom-left
        drawLine(c, Offset(left, bottom), Offset(left + len, bottom), stroke, StrokeCap.Round)
        drawLine(c, Offset(left, bottom), Offset(left, bottom - len), stroke, StrokeCap.Round)
        // Bottom-right
        drawLine(c, Offset(right, bottom), Offset(right - len, bottom), stroke, StrokeCap.Round)
        drawLine(c, Offset(right, bottom), Offset(right, bottom - len), stroke, StrokeCap.Round)
    }
}

@Composable
fun QrScanner(modifier: Modifier, torch: Boolean = false, onCode: (String) -> Unit) {
    val ctx = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val found by rememberUpdatedState(onCode)
    val preview = remember { PreviewView(ctx).apply { scaleType = PreviewView.ScaleType.FILL_CENTER } }
    var cam by remember { mutableStateOf<Camera?>(null) }

    DisposableEffect(torch, cam) {
        runCatching { cam?.cameraControl?.enableTorch(torch) }
        onDispose {}
    }

    DisposableEffect(owner) {
        val executor = Executors.newSingleThreadExecutor()
        val scanner = BarcodeScanning.getClient(BarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).build())
        val future = ProcessCameraProvider.getInstance(ctx)
        future.addListener({
            val provider = future.get()
            val p = Preview.Builder().build().also { it.surfaceProvider = preview.surfaceProvider }
            val analysis = ImageAnalysis.Builder().setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST).build()
            analysis.setAnalyzer(executor) { proxy ->
                @androidx.annotation.OptIn(androidx.camera.core.ExperimentalGetImage::class)
                val image = proxy.image
                if (image == null) {
                    proxy.close()
                    return@setAnalyzer
                }
                scanner.process(InputImage.fromMediaImage(image, proxy.imageInfo.rotationDegrees))
                    .addOnSuccessListener { codes ->
                        codes.firstNotNullOfOrNull { it.rawValue }?.let { v -> ContextCompat.getMainExecutor(ctx).execute { found(v) } }
                    }
                    .addOnCompleteListener { proxy.close() }
            }
            runCatching {
                provider.unbindAll()
                cam = provider.bindToLifecycle(owner, CameraSelector.DEFAULT_BACK_CAMERA, p, analysis)
            }
        }, ContextCompat.getMainExecutor(ctx))
        onDispose {
            runCatching { future.get().unbindAll() }
            cam = null
            scanner.close()
            executor.shutdown()
        }
    }
    AndroidView({ preview }, modifier)
}
