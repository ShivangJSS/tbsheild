package org.reach.tbshield.tbshield_lab

import android.os.Build
import android.os.Bundle
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import android.security.keystore.StrongBoxUnavailableException
import android.util.Base64
import android.view.WindowManager
import io.flutter.embedding.android.FlutterFragmentActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec

// FlutterFragmentActivity: needed for the fingerprint / phone-lock prompt (local_auth).
class MainActivity : FlutterFragmentActivity() {
    private val store = "AndroidKeyStore"

    override fun onCreate(savedInstanceState: Bundle?) {
        // Screens of this app show people's names, tests and results: no screenshots, no screen recording,
        // and nothing readable in the list of recent apps.
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        super.onCreate(savedInstanceState)
    }

    // The phone's signing key lives in the Android key store. The private key never leaves it: this code can only ask for a signature.
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "org.reach.tbshield/keystore").setMethodCallHandler { call, result ->
            val alias = call.argument<String>("alias")
            if (alias.isNullOrEmpty()) { result.error("bad_alias", "No key name given", null); return@setMethodCallHandler }
            try {
                when (call.method) {
                    "publicKey" -> result.success(Base64.encodeToString(publicKey(alias), Base64.NO_WRAP))
                    "sign" -> {
                        // No key yet: this user has not signed in on this phone since the app moved to the key store (an update from 1.2).
                        if (!keys().containsAlias(alias)) { result.error("no_key", "No key for this user on this phone", null); return@setMethodCallHandler }
                        result.success(Base64.encodeToString(sign(alias, call.argument<ByteArray>("data")!!), Base64.NO_WRAP))
                    }
                    "inHardware" -> result.success(inHardware(alias))
                    "delete" -> { keys().deleteEntry(alias); result.success(null) }
                    else -> result.notImplemented()
                }
            } catch (e: Exception) {
                result.error("keystore", e.javaClass.simpleName, null)       // no details: nothing about the key is passed on
            }
        }
    }

    private fun keys(): KeyStore = KeyStore.getInstance(store).apply { load(null) }

    private fun make(alias: String, strongBox: Boolean) {
        val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
        if (strongBox && Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) spec.setIsStrongBoxBacked(true)
        KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, store).apply { initialize(spec.build()) }.generateKeyPair()
    }

    /** The public key (X.509 SubjectPublicKeyInfo). The key pair is made the first time it is asked for. */
    private fun publicKey(alias: String): ByteArray {
        if (!keys().containsAlias(alias)) {
            try { make(alias, true) } catch (e: Exception) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P && e is StrongBoxUnavailableException) make(alias, false) else if (!keys().containsAlias(alias)) make(alias, false)
            }
        }
        return keys().getCertificate(alias).publicKey.encoded
    }

    private fun sign(alias: String, data: ByteArray): ByteArray {
        val key = keys().getKey(alias, null) as PrivateKey
        return Signature.getInstance("SHA256withECDSA").apply { initSign(key); update(data) }.sign()
    }

    private fun inHardware(alias: String): Boolean {
        val key = keys().getKey(alias, null) as? PrivateKey ?: return false
        val info = KeyFactory.getInstance(key.algorithm, store).getKeySpec(key, KeyInfo::class.java)
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) info.securityLevel != KeyProperties.SECURITY_LEVEL_SOFTWARE else @Suppress("DEPRECATION") info.isInsideSecureHardware
    }
}
