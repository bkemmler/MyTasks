package de.mytasks.app

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

/**
 * Verschlüsselte Konfiguration: nur die Server-URL.
 *
 * Seit 1.3.0 gibt es nur noch Pangolin-SSO (Login im WebView, Sitzung
 * per Cookie). Der Access-Token-Modus ist entfallen: Die uikit-Oberfläche
 * läuft über eine WebSocket, und deren Handshake kann das WebView nicht
 * mit Custom-Headern versehen.
 *
 * EncryptedSharedPreferences mit Hardware-gestütztem MasterKey;
 * allowBackup=false im Manifest verhindert zusätzlich die Ausleitung
 * über Device-Backups.
 */
class ConfigStore(context: Context) {

    private val prefs: SharedPreferences by lazy {
        val masterKey = MasterKey.Builder(context)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
            .build()

        EncryptedSharedPreferences.create(
            context,
            "mytasks_secure_prefs",
            masterKey,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
        )
    }

    var serverUrl: String
        get() = prefs.getString(KEY_URL, "") ?: ""
        set(value) = prefs.edit().putString(KEY_URL, value.trimEnd('/')).apply()

    val isConfigured: Boolean
        get() = serverUrl.startsWith("https://")

    /** Tokens und Modus aus Versionen bis 1.2.x entfernen (werden nicht mehr gebraucht). */
    fun removeLegacyTokens() {
        prefs.edit().remove(KEY_TOKEN_ID).remove(KEY_TOKEN).remove(KEY_AUTH_MODE).apply()
    }

    companion object {
        private const val KEY_URL = "server_url"
        private const val KEY_TOKEN_ID = "p_access_token_id"
        private const val KEY_TOKEN = "p_access_token"
        private const val KEY_AUTH_MODE = "auth_mode"
    }
}
