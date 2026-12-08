package app.auren.phone.ui

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathFillType
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.unit.dp

/** Lightweight geometric icons (avoids adding 20+ MB of material-icons-extended to the APK). */
object AuIcons {
    val Copy: ImageVector by lazy {
        vec("Copy") {
            path(
                fill = null, stroke = SolidColor(Color.Black), strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(9f, 9f); lineTo(20f, 9f); lineTo(20f, 20f); lineTo(9f, 20f); close()
                moveTo(5f, 15f); lineTo(4f, 15f); lineTo(4f, 4f); lineTo(15f, 4f); lineTo(15f, 5f)
            }
        }
    }

    val Paste: ImageVector by lazy {
        vec("Paste") {
            path(
                fill = null, stroke = SolidColor(Color.Black), strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(9f, 4f); lineTo(15f, 4f); lineTo(15f, 7f); lineTo(9f, 7f); close()
                moveTo(9f, 5f); lineTo(6f, 5f); lineTo(6f, 20f); lineTo(18f, 20f); lineTo(18f, 5f); lineTo(15f, 5f)
                moveTo(9.5f, 12f); lineTo(14.5f, 12f)
                moveTo(9.5f, 15.5f); lineTo(14.5f, 15.5f)
            }
        }
    }

    val Speaker: ImageVector by lazy {
        vec("Speaker") {
            path(
                fill = null, stroke = SolidColor(Color.Black), strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(4f, 9.5f); lineTo(8f, 9.5f); lineTo(13f, 5.5f); lineTo(13f, 18.5f); lineTo(8f, 14.5f); lineTo(4f, 14.5f); close()
                moveTo(16.5f, 9f); lineTo(17.5f, 10.5f); lineTo(17.5f, 13.5f); lineTo(16.5f, 15f)
                moveTo(19.5f, 6.5f); lineTo(20.5f, 9.5f); lineTo(20.5f, 14.5f); lineTo(19.5f, 17.5f)
            }
        }
    }

    val Wave: ImageVector by lazy {
        vec("Wave") {
            path(
                fill = null, stroke = SolidColor(Color.Black), strokeLineWidth = 2.2f,
                strokeLineCap = StrokeCap.Round,
            ) {
                moveTo(4f, 10f); lineTo(4f, 14f)
                moveTo(8f, 6f); lineTo(8f, 18f)
                moveTo(12f, 3.5f); lineTo(12f, 20.5f)
                moveTo(16f, 7f); lineTo(16f, 17f)
                moveTo(20f, 10f); lineTo(20f, 14f)
            }
        }
    }

    val Terminal: ImageVector by lazy {
        vec("Terminal") {
            path(
                fill = null, stroke = SolidColor(Color.Black), strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(3.5f, 5f); lineTo(20.5f, 5f); lineTo(20.5f, 19f); lineTo(3.5f, 19f); close()
                moveTo(7.5f, 9.5f); lineTo(10.5f, 12f); lineTo(7.5f, 14.5f)
                moveTo(12.5f, 14.5f); lineTo(16.5f, 14.5f)
            }
        }
    }

    val Spark: ImageVector by lazy {
        vec("Spark") {
            path(fill = SolidColor(Color.Black), pathFillType = PathFillType.NonZero) {
                moveTo(12f, 2f)
                lineTo(14.4f, 9.6f)
                lineTo(22f, 12f)
                lineTo(14.4f, 14.4f)
                lineTo(12f, 22f)
                lineTo(9.6f, 14.4f)
                lineTo(2f, 12f)
                lineTo(9.6f, 9.6f)
                close()
            }
        }
    }

    val Stop: ImageVector by lazy {
        vec("Stop") {
            path(fill = SolidColor(Color.Black)) {
                moveTo(6.5f, 6.5f); lineTo(17.5f, 6.5f); lineTo(17.5f, 17.5f); lineTo(6.5f, 17.5f); close()
            }
        }
    }

    val Tune: ImageVector by lazy {
        vec("Tune") {
            path(
                fill = null, stroke = SolidColor(Color.Black), strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
            ) {
                moveTo(4f, 7f); lineTo(20f, 7f)
                moveTo(4f, 12f); lineTo(20f, 12f)
                moveTo(4f, 17f); lineTo(20f, 17f)
                moveTo(9f, 4.8f); lineTo(9f, 9.2f)
                moveTo(15f, 9.8f); lineTo(15f, 14.2f)
                moveTo(10f, 14.8f); lineTo(10f, 19.2f)
            }
        }
    }

    val Pin: ImageVector by lazy {
        vec("Pin") {
            path(
                fill = null, stroke = SolidColor(Color.Black), strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(8f, 4f); lineTo(16f, 4f)
                moveTo(9.5f, 4f); lineTo(9f, 11f); lineTo(6.5f, 14f); lineTo(17.5f, 14f); lineTo(15f, 11f); lineTo(14.5f, 4f)
                moveTo(12f, 14f); lineTo(12f, 20.5f)
            }
        }
    }

    val OpenExternal: ImageVector by lazy {
        vec("OpenExternal") {
            path(
                fill = null, stroke = SolidColor(Color.Black), strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(14f, 4.5f); lineTo(19.5f, 4.5f); lineTo(19.5f, 10f)
                moveTo(11f, 13f); lineTo(19.5f, 4.5f)
                moveTo(18f, 14f); lineTo(18f, 19.5f); lineTo(4.5f, 19.5f); lineTo(4.5f, 6f); lineTo(10f, 6f)
            }
        }
    }

    val ArrowDown: ImageVector by lazy {
        vec("ArrowDown") {
            path(
                fill = null, stroke = SolidColor(Color.Black), strokeLineWidth = 2.2f,
                strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 4.5f); lineTo(12f, 19f)
                moveTo(6.5f, 13.5f); lineTo(12f, 19f); lineTo(17.5f, 13.5f)
            }
        }
    }

    val Torch: ImageVector by lazy {
        vec("Torch") {
            path(
                fill = null, stroke = SolidColor(Color.Black), strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(13f, 2.5f); lineTo(6f, 13f); lineTo(12f, 13f); lineTo(11f, 21.5f); lineTo(18f, 11f); lineTo(12f, 11f); close()
            }
        }
    }

    val ScreenShare: ImageVector by lazy {
        vec("ScreenShare") {
            path(
                fill = null, stroke = SolidColor(Color.Black), strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(3f, 5f); lineTo(21f, 5f); lineTo(21f, 16f); lineTo(3f, 16f); close()
                moveTo(8f, 20f); lineTo(16f, 20f)
                moveTo(12f, 16f); lineTo(12f, 20f)
            }
            path(fill = SolidColor(Color.Black)) {
                moveTo(10f, 8.2f); lineTo(15.2f, 10.7f); lineTo(10f, 13.2f); close()
            }
        }
    }

    private fun vec(name: String, block: ImageVector.Builder.() -> Unit): ImageVector =
        ImageVector.Builder(
            name = name,
            defaultWidth = 24.dp,
            defaultHeight = 24.dp,
            viewportWidth = 24f,
            viewportHeight = 24f,
        ).apply(block).build()
}
