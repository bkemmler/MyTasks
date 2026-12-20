package de.mytasks.app

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.graphics.Bitmap
import android.os.Bundle
import android.view.View
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.ProgressBar
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat

/**
 * Hauptansicht: WebView auf die MyTasks-Oberfläche (uikit) hinter Pangolin.
 *
 * Nur Pangolin-SSO: keine Header, keine Intercepts. Pangolin leitet ggf.
 * zur Anmeldung um (bleibt im WebView, auch auf fremdem Auth-Host), danach
 * läuft die Sitzung über Cookies — auch für die WebSocket der Oberfläche.
 */
class MainActivity : AppCompatActivity() {

    private lateinit var config: ConfigStore
    private lateinit var webView: WebView
    private lateinit var progress: ProgressBar
    private lateinit var errorView: TextView
    private lateinit var errorBox: View
    private lateinit var retryButton: Button
    private lateinit var settingsButton: View

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        config = ConfigStore(this)
        config.removeLegacyTokens()

        // Ohne Konfiguration → Settings-Screen
        if (!config.isConfigured) {
            startSettings(freshStart = true)
            return
        }

        // Edge-to-Edge (Pflicht ab targetSdk 35): Systemleisten als Padding
        // aufs Root-Layout, damit WebView-Inhalt UND ⚙-Overlay unterhalb
        // von Status-/Navigationsleiste sitzen statt darunter.
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.root)) { v, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        webView = findViewById(R.id.webview)
        progress = findViewById(R.id.progress)
        errorView = findViewById(R.id.text_error)
        retryButton = findViewById(R.id.btn_retry)
        settingsButton = findViewById(R.id.btn_open_settings)
        errorBox = findViewById(R.id.error_box)

        // Nur in Debug-APKs: Remote-Debugging via Desktop-Chrome
        // (chrome://inspect). Release-Builds: aus.
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)

        webView.settings.javaScriptEnabled = true
        webView.settings.domStorageEnabled = true
        // Pangolin-Session und uikit-Login laufen über Cookies. Third-Party-
        // Cookies sind nötig, falls das Pangolin-Cookie auf der Auth-Domain liegt.
        val cookieManager = CookieManager.getInstance()
        cookieManager.setAcceptCookie(true)
        cookieManager.setAcceptThirdPartyCookies(webView, true)
        webView.settings.userAgentString =
            "${webView.settings.userAgentString} MyTasksAndroid/${BuildConfig.VERSION_NAME}"

        webView.webViewClient = object : WebViewClient() {

            // Anmelde-Flow läuft über Pangolin-Hosts — alles bleibt im WebView.
            override fun shouldOverrideUrlLoading(
                view: WebView,
                request: WebResourceRequest,
            ): Boolean = false

            override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {
                progress.visibility = View.VISIBLE
                errorBox.visibility = View.GONE
            }

            override fun onPageFinished(view: WebView, url: String) {
                progress.visibility = View.GONE
            }

            override fun onReceivedHttpError(
                view: WebView,
                request: WebResourceRequest,
                errorResponse: WebResourceResponse,
            ) {
                // Nur Haupt-Navigation reagiert auf 401/403 — Subressourcen
                // (Favicon etc.) dürfen nicht die App blockieren.
                if (request.isForMainFrame &&
                    (errorResponse.statusCode == 401 || errorResponse.statusCode == 403)
                ) {
                    errorView.text = getString(R.string.error_sso_rejected_short)
                    errorBox.visibility = View.VISIBLE
                }
            }
        }

        retryButton.setOnClickListener { loadApp() }
        settingsButton.setOnClickListener { startSettings() }

        // ⚙-Overlay: jederzeit in die Konfiguration
        findViewById<View>(R.id.btn_gear).setOnClickListener { startSettings() }

        loadApp()
    }

    private fun loadApp() {
        webView.loadUrl(config.serverUrl)
    }

    private fun startSettings(freshStart: Boolean = false) {
        val intent = Intent(this, SettingsActivity::class.java)
        startActivity(intent)
        if (freshStart) finish()
    }

    companion object {
        fun start(activity: Activity) {
            activity.startActivity(Intent(activity, MainActivity::class.java))
        }
    }

    override fun onBackPressed() {
        if (::webView.isInitialized && webView.canGoBack()) {
            webView.goBack()
        } else {
            super.onBackPressed()
        }
    }
}
