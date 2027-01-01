package com.orcatalk.app.notify

import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.orcatalk.app.data.CharacterProfile
import com.orcatalk.app.data.ChatMessage
import com.orcatalk.app.data.Ipv4FirstDns
import com.orcatalk.app.data.OrcaApiClient
import com.orcatalk.app.data.ServerPrefs
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.ConnectionPool
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

/** Keeps a persistent lightweight WebSocket to the PC hub for background messenger-style notifications. */
class OrcaSyncService : Service() {
    companion object {
        private const val ACTION_REFRESH = "com.orcatalk.app.ACTION_REFRESH_SYNC"

        fun start(context: Context) {
            val prefs = ServerPrefs(context)
            if (!prefs.notificationsEnabled || !prefs.bgServiceEnabled) return
            val intent = Intent(context, OrcaSyncService::class.java).apply {
                action = ACTION_REFRESH
            }
            runCatching {
                ContextCompat.startForegroundService(context, intent)
            }
        }

        fun stop(context: Context) {
            runCatching {
                context.stopService(Intent(context, OrcaSyncService::class.java))
            }
        }
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private lateinit var prefs: ServerPrefs
    private lateinit var notifier: NotificationHelper
    private lateinit var apiClient: OrcaApiClient

    private val wsClient = OkHttpClient.Builder()
        .connectionPool(ConnectionPool(2, 25, TimeUnit.SECONDS))
        .dns(Ipv4FirstDns)
        .retryOnConnectionFailure(true)
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .callTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(40, TimeUnit.SECONDS)
        .build()

    private val roomCache = ConcurrentHashMap<Int, CharacterProfile>()
    private var wsLoopJob: Job? = null
    private var activeWs: WebSocket? = null
    private var lastEndpointKey: String = ""

    override fun onCreate() {
        super.onCreate()
        prefs = ServerPrefs(this)
        notifier = NotificationHelper(this)
        apiClient = OrcaApiClient(prefs, scope, this)
        apiClient.registerNetworkMonitor {
            runCatching { wsClient.connectionPool.evictAll() }
            activeWs?.cancel()
        }
        promoteForeground(connected = false)
        startWsLoop()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (!prefs.notificationsEnabled || !prefs.bgServiceEnabled) {
            stopSelf()
            return START_NOT_STICKY
        }
        val key = "${prefs.wsUrl()}|${prefs.deviceToken}"
        if (key != lastEndpointKey || wsLoopJob?.isActive != true) {
            lastEndpointKey = key
            activeWs?.cancel()
            if (wsLoopJob?.isActive != true) {
                startWsLoop()
            }
        }
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        apiClient.unregisterNetworkMonitor()
        wsLoopJob?.cancel()
        activeWs?.close(1000, "Service stopped")
        scope.cancel()
        super.onDestroy()
    }

    private fun promoteForeground(connected: Boolean) {
        val notif = notifier.buildForegroundSyncNotification(connected, prefs.endpointModeLabel())
        val fgType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING
        } else {
            0
        }
        runCatching {
            ServiceCompat.startForeground(this, NotificationHelper.FG_NOTIF_ID, notif, fgType)
        }
    }

    private fun updateFgNotification(connected: Boolean) {
        val mgr = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        runCatching {
            mgr.notify(
                NotificationHelper.FG_NOTIF_ID,
                notifier.buildForegroundSyncNotification(connected, prefs.endpointModeLabel()),
            )
        }
    }

    private fun startWsLoop() {
        wsLoopJob?.cancel()
        wsLoopJob = scope.launch {
            var backoffMs = 1500L
            lastEndpointKey = "${prefs.wsUrl()}|${prefs.deviceToken}"
            while (isActive) {
                if (!prefs.notificationsEnabled || !prefs.bgServiceEnabled) break
                runCatching { apiClient.probeAndSelectEndpoint(force = false) }
                val url = prefs.wsUrl()
                val token = prefs.deviceToken
                val closedSignal = CompletableDeferred<Int>()
                val reqBuilder = Request.Builder().url(url)
                if (token.isNotBlank()) {
                    reqBuilder.header("Authorization", "Bearer $token")
                }

                val listener = object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) {
                        backoffMs = 1500L
                        updateFgNotification(connected = true)
                    }

                    override fun onMessage(webSocket: WebSocket, text: String) {
                        handlePayload(text)
                    }

                    override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                        updateFgNotification(connected = false)
                        closedSignal.complete(response?.code ?: 0)
                    }

                    // OkHttp reports onClosed only after this side has answered the close.
                    override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                        webSocket.close(code, null)
                    }

                    override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                        updateFgNotification(connected = false)
                        closedSignal.complete(code)
                    }
                }

                activeWs = wsClient.newWebSocket(reqBuilder.build(), listener)
                val closeCode = closedSignal.await()
                activeWs = null
                if (!isActive) break
                if (closeCode == 401 || closeCode == 4401) {
                    delay(15_000L)
                } else {
                    runCatching { wsClient.connectionPool.evictAll() }
                    apiClient.evictConnections()
                    runCatching { apiClient.probeAndSelectEndpoint(force = true) }
                    delay(backoffMs)
                    backoffMs = (backoffMs * 16 / 10).coerceAtMost(15_000L)
                }
            }
        }
    }

    private fun handlePayload(raw: String) {
        runCatching {
            val obj = JSONObject(raw)
            when (obj.optString("type")) {
                "init_state" -> {
                    val rUrl = ServerPrefs.normalizeUrl(obj.optString("remote_url", ""))
                    if (rUrl.startsWith("http://", true) || rUrl.startsWith("https://", true)) {
                        prefs.remoteUrl = rUrl
                    }
                    val charsArr = obj.optJSONArray("characters") ?: JSONArray()
                    for (i in 0 until charsArr.length()) {
                        charsArr.optJSONObject(i)?.let { cObj ->
                            val profile = CharacterProfile.fromJson(cObj)
                            roomCache[profile.id] = profile
                        }
                    }
                }
                "remote_updated" -> {
                    val rUrl = ServerPrefs.normalizeUrl(obj.optString("remote_url", ""))
                    if (rUrl.startsWith("http://", true) || rUrl.startsWith("https://", true)) {
                        prefs.remoteUrl = rUrl
                    }
                }
                "characters_updated" -> {
                    scope.launch { refreshCharactersCache() }
                }
                "character_seen" -> {
                    val cid = obj.optInt("character_id", -1)
                    if (cid > 0) notifier.cancelRoomNotification(cid)
                }
                "message" -> {
                    val msgObj = obj.optJSONObject("message") ?: return
                    val msg = ChatMessage.fromJson(msgObj)
                    if (msg.role != "assistant") return
                    if (!prefs.notificationsEnabled) return
                    if (!NotificationState.shouldNotify(msg.characterId)) return
                    if (!NotificationState.markNotifiedIfNew(msg.id)) return

                    scope.launch {
                        val room = roomCache[msg.characterId] ?: run {
                            refreshCharactersCache()
                            roomCache[msg.characterId]
                        }
                        if (room?.isMuted == true) return@launch
                        val roomName = room?.name ?: msg.senderName.ifBlank { "OrcaTalk" }
                        val isGroup = room?.isGroup == true
                        val senderName = if (isGroup && msg.senderName.isNotBlank()) msg.senderName else roomName
                        val avatarImg = if (isGroup && msg.senderAvatarImage.isNotBlank()) {
                            msg.senderAvatarImage
                        } else {
                            room?.avatarImage.orEmpty()
                        }
                        val avatarCol = if (isGroup && msg.senderAvatarColor.isNotBlank()) {
                            msg.senderAvatarColor
                        } else {
                            room?.avatarColor ?: "#2391A6"
                        }
                        val avatarTxt = if (isGroup && msg.senderName.isNotBlank()) {
                            msg.senderName.take(1)
                        } else {
                            room?.avatarText ?: roomName.take(1)
                        }
                        notifier.showMessageNotification(
                            characterId = msg.characterId,
                            roomName = roomName,
                            senderName = senderName,
                            body = msg.content,
                            avatarImage = avatarImg,
                            avatarText = avatarTxt,
                            avatarColor = avatarCol,
                            isGroup = isGroup,
                            playSound = prefs.soundEnabled,
                            messageId = 0, // already marked above before async lookup
                        )
                    }
                }
            }
        }
    }

    private suspend fun refreshCharactersCache() {
        runCatching { apiClient.listCharacters() }.onSuccess { list ->
            for (c in list) {
                roomCache[c.id] = c
            }
        }
    }
}
