package app.auren.phone

import android.content.Context
import android.hardware.biometrics.BiometricManager
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.util.Base64
import android.util.Log
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec

/**
 * The phone as an approval key (protocol-v2 §1): an EC P-256 key in the Android Keystore that signs only
 * behind a strong biometric, every use. The PC keeps its public half (`key.register`, on every connect) and
 * takes an approval only with a signature over [message]. No strong biometric enrolled: no key.
 */
object ApprovalKey {
    private const val ALIAS = "auren-approval"
    private const val STORE = "AndroidKeyStore"

    /** A strong biometric (Class 3) is enrolled, so a key can be made and used. */
    fun available(ctx: Context): Boolean {
        val bm = ctx.getSystemService(BiometricManager::class.java) ?: return false
        return if (Build.VERSION.SDK_INT >= 30) {
            bm.canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG) == BiometricManager.BIOMETRIC_SUCCESS
        } else {
            @Suppress("DEPRECATION")
            bm.canAuthenticate() == BiometricManager.BIOMETRIC_SUCCESS
        }
    }

    /**
     * The public key to register (base64 X.509 SubjectPublicKeyInfo DER), made on first use; null when none can be.
     * Blocking. Synchronized with [signer]: two reconnects' registrations (or a registration and an invalidated
     * key's delete) never both see no key and make two, so the key the PC pins is the one that signs.
     */
    @Synchronized
    fun publicKey(ctx: Context): String? = try {
        val ks = keyStore()
        val cert = ks.getCertificate(ALIAS) ?: if (available(ctx)) {
            generate()
            ks.getCertificate(ALIAS)
        } else null
        cert?.publicKey?.encoded?.let { Base64.encodeToString(it, Base64.NO_WRAP) }
    } catch (e: Exception) {
        Log.w("Auren", "approval key unavailable", e)
        null
    }

    /** A signer for one approval, to pass to BiometricPrompt; or why there's none. */
    sealed interface Signer {
        data class Ready(val signature: Signature) : Signer
        data class Missing(val why: String) : Signer
    }

    @Synchronized
    fun signer(ctx: Context): Signer {
        return try {
            val key = keyStore().getKey(ALIAS, null) as? PrivateKey
                ?: return Signer.Missing(if (available(ctx)) NOT_REGISTERED else NO_BIOMETRIC)
            Signer.Ready(Signature.getInstance("SHA256withECDSA").apply { initSign(key) })
        } catch (_: KeyPermanentlyInvalidatedException) {
            // The fingerprints changed: this key can never sign again. The next connect makes a new one, which the
            // PC takes only after pairing again (it keeps the first key it saw).
            runCatching { keyStore().deleteEntry(ALIAS) }
            Signer.Missing(INVALIDATED)
        } catch (e: Exception) {
            Log.w("Auren", "approval key failed", e)
            Signer.Missing("Couldn't use this phone's approval key. Approve it at your PC.")
        }
    }

    /** What the signature covers: the alert, the action and the PC's single-use challenge. */
    fun message(alertId: String, action: String, challenge: String): ByteArray =
        "auren-approval\n$alertId\n$action\n$challenge".toByteArray(Charsets.UTF_8)

    private fun keyStore() = KeyStore.getInstance(STORE).apply { load(null) }

    private fun generate() {
        val b = KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .setUserAuthenticationRequired(true)
            .setInvalidatedByBiometricEnrollment(true)
        if (Build.VERSION.SDK_INT >= 30) {
            b.setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
        } else {
            @Suppress("DEPRECATION")
            b.setUserAuthenticationValidityDurationSeconds(-1)
        }
        KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, STORE).apply { initialize(b.build()) }.generateKeyPair()
    }

    const val NO_BIOMETRIC = "Add a fingerprint in Settings to approve from this phone, then open Auren while your PC is on."
    const val NOT_REGISTERED = "This phone's approval key isn't set up yet. Open Auren while your PC is on, then try again."
    const val INVALIDATED = "Your fingerprints changed, so this phone's approval key was reset. Pair the phone again to approve from it."
}
