package app.auren.phone

import android.content.Context
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.content.pm.ResolveInfo
import android.os.Build
import android.provider.Telephony
import android.telecom.TelecomManager
import android.view.inputmethod.InputMethodManager
import java.util.Locale

/** A launchable app on this phone. [category]: "finance" for banking and payments (best effort), else Android's. */
data class PhoneApp(val pkg: String, val name: String, val category: String) {
    val finance get() = category == "finance"
}

/** The apps on this phone, for the start sheet, `apps.list` and what Focus Lock never locks. */
object PhoneApps {
    @Suppress("DEPRECATION")
    private fun query(pm: PackageManager, intent: Intent): List<ResolveInfo> =
        if (Build.VERSION.SDK_INT >= 33) pm.queryIntentActivities(intent, PackageManager.ResolveInfoFlags.of(0))
        else pm.queryIntentActivities(intent, 0)

    /** Every launchable app but Auren, by name. */
    fun launchable(ctx: Context): List<PhoneApp> {
        val pm = ctx.packageManager
        val main = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        return query(pm, main).map { r ->
            val label = r.loadLabel(pm).toString()
            val pkg = r.activityInfo.packageName
            PhoneApp(pkg, label, category(r.activityInfo.applicationInfo, pkg, label))
        }.filter { it.pkg != ctx.packageName }.distinctBy { it.pkg }.sortedBy { it.name.lowercase(Locale.ROOT) }
    }

    private fun category(info: ApplicationInfo?, pkg: String, label: String): String {
        if (Focus.financeGuess(pkg, label)) return "finance"
        return when (info?.category) {
            ApplicationInfo.CATEGORY_GAME -> "game"
            ApplicationInfo.CATEGORY_AUDIO -> "audio"
            ApplicationInfo.CATEGORY_VIDEO -> "video"
            ApplicationInfo.CATEGORY_IMAGE -> "image"
            ApplicationInfo.CATEGORY_SOCIAL -> "social"
            ApplicationInfo.CATEGORY_NEWS -> "news"
            ApplicationInfo.CATEGORY_MAPS -> "maps"
            ApplicationInfo.CATEGORY_PRODUCTIVITY -> "productivity"
            else -> if (Build.VERSION.SDK_INT >= 31 && info?.category == ApplicationInfo.CATEGORY_ACCESSIBILITY) "accessibility" else ""
        }
    }

    /**
     * What this phone never locks beyond [Focus.NEVER_LOCK]: Auren, the home screens, the keyboards, the
     * default dialer and SMS app, Settings, and the banking and payments apps.
     */
    fun exempt(ctx: Context, apps: List<PhoneApp> = launchable(ctx)): Set<String> {
        val pm = ctx.packageManager
        val out = HashSet<String>()
        out += ctx.packageName
        runCatching { query(pm, Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)).forEach { out += it.activityInfo.packageName } }
        runCatching {
            ctx.getSystemService(InputMethodManager::class.java)?.enabledInputMethodList?.forEach { out += it.packageName }
        }
        runCatching { ctx.getSystemService(TelecomManager::class.java)?.defaultDialerPackage?.let { out += it } }
        runCatching { Telephony.Sms.getDefaultSmsPackage(ctx)?.let { out += it } }
        runCatching {
            query(pm, Intent(android.provider.Settings.ACTION_SETTINGS)).forEach { out += it.activityInfo.packageName }
        }
        apps.filter { it.finance }.forEach { out += it.pkg }
        return out
    }

    fun label(ctx: Context, pkg: String): String = try {
        val pm = ctx.packageManager
        pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)).toString()
    } catch (_: PackageManager.NameNotFoundException) {
        pkg
    }
}
