package de.mytasks.app

import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.ProgressBar
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import java.util.concurrent.TimeUnit

/**
 * Konfigurationsscreen: nur die Server-URL (Pangolin-SSO).
 *
 * Test-GET ohne Header (Redirects zur Pangolin-Anmeldung werden gefolgt):
 *  - erreichbar → URL speichern, Login erfolgt im WebView
 *  - keine HTTP-Antwort → Fehlermeldung
 */
class SettingsActivity : AppCompatActivity() {

    private lateinit var config: ConfigStore
    private val client by lazy {
        OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(15, TimeUnit.SECONDS)
            .build()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_settings)

        // Edge-to-Edge: Formular unterhalb der Statusleiste beginnen lassen
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.settings_root)) { v, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        config = ConfigStore(this)

        val urlInput = findViewById<EditText>(R.id.input_url)
        val saveButton = findViewById<Button>(R.id.btn_save)
        val statusText = findViewById<TextView>(R.id.text_status)
        val progress = findViewById<ProgressBar>(R.id.progress)

        urlInput.setText(config.serverUrl)

        saveButton.setOnClickListener {
            val url = urlInput.text.toString().trim()
            if (!url.startsWith("https://")) {
                statusText.text = getString(R.string.error_https_required)
                return@setOnClickListener
            }

            progress.visibility = View.VISIBLE
            statusText.text = getString(R.string.status_testing)
            saveButton.isEnabled = false

            CoroutineScope(Dispatchers.IO).launch {
                val error = testConnection(url)
                withContext(Dispatchers.Main) {
                    progress.visibility = View.GONE
                    saveButton.isEnabled = true
                    if (error == null) {
                        config.serverUrl = url
                        MainActivity.start(this@SettingsActivity)
                        finish()
                    } else {
                        statusText.text = getString(R.string.error_unreachable, error.take(120))
                    }
                }
            }
        }
    }

    /**
     * Erreichbarkeits-Test ohne Header, als GET mit Browser-User-Agent
     * (manche Gateways behandeln HEAD anders als GET).
     *
     * Ein 401/403 oder Redirect zur Anmeldung ist KEIN Fehler — „noch nicht
     * angemeldet" ist der Normalfall vor dem ersten Login. Nur wenn gar keine
     * HTTP-Antwort kommt (Netzwerk-/TLS-Fehler), wird blockiert.
     *
     * @return null bei Erfolg, sonst die Fehlermeldung
     */
    private fun testConnection(url: String): String? {
        return try {
            val request = okhttp3.Request.Builder()
                .url(url)
                .header(
                    "User-Agent",
                    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 " +
                        "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36 " +
                        "MyTasksAndroid",
                )
                .get()
                .build()
            client.newCall(request).execute().use { null }
        } catch (e: Exception) {
            e.message ?: e.javaClass.simpleName
        }
    }
}
