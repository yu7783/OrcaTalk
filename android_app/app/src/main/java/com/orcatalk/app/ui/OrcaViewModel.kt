package com.orcatalk.app.ui

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.orcatalk.app.data.AppSettings
import com.orcatalk.app.data.AttachmentInfo
import com.orcatalk.app.data.CharacterProfile
import com.orcatalk.app.data.ChatMessage
import com.orcatalk.app.data.DebugLogEntry
import com.orcatalk.app.data.DiscoveredPc
import com.orcatalk.app.data.LiveStatus
import com.orcatalk.app.data.LoreEntry
import com.orcatalk.app.data.OrcaApiClient
import com.orcatalk.app.data.PairingPayload
import com.orcatalk.app.data.PresetInfo
import com.orcatalk.app.data.RagHit
import com.orcatalk.app.data.ScheduleSlot
import com.orcatalk.app.data.ServerPrefs
import com.orcatalk.app.data.WsEvent
import com.orcatalk.app.data.discoverPcOnLan
import com.orcatalk.app.notify.OrcaSyncService
import com.orcatalk.app.notify.NotificationHelper
import com.orcatalk.app.notify.NotificationState
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject

data class OrcaUiState(
    val loading: Boolean = true,
    val connectionError: String? = null,
    val openChatCharacterId: Int? = null,
    val chatLoading: Boolean = false,
    val chatError: String? = null,
    val failedDraft: String? = null,
    val activeCharacter: CharacterProfile? = null,
    val characters: List<CharacterProfile> = emptyList(),
    val presets: List<PresetInfo> = emptyList(),
    val messages: List<ChatMessage> = emptyList(),
    val settings: AppSettings = AppSettings(),
    val schedules: Map<String, List<ScheduleSlot>> = emptyMap(),
    val lore: List<LoreEntry> = emptyList(),
    val status: LiveStatus = LiveStatus(),
    val debugLogs: List<DebugLogEntry> = emptyList(),
    val isTyping: Boolean = false,
    val typingSenderId: Int? = null,
    val typingSenderName: String = "",
    val soundEnabled: Boolean = true,
    val notificationsEnabled: Boolean = true,
    val bgServiceEnabled: Boolean = true,
    val notifPermissionGranted: Boolean = true,
    val pcHost: String = "192.168.1.2",
    val pcPort: Int = 8000,
    val lanUrl: String = "http://192.168.1.2:8000",
    val remoteUrl: String = "",
    val activeUrl: String = "http://192.168.1.2:8000",
    val activeEndpointLabel: String = "🏠 自宅LAN",
    val isPaired: Boolean = false,
    val discoveredPcs: List<DiscoveredPc> = emptyList(),
    val isDiscovering: Boolean = false,
    val toastMessage: String? = null,
    val viewingAttachment: AttachmentInfo? = null,
    val viewingAttachmentContent: String? = null,
    val viewingAttachmentLoading: Boolean = false,
    val viewingAttachmentError: String? = null,
) {
    val totalUnreadCount: Int
        get() = characters.sumOf { it.unreadCount }
}

class OrcaViewModel(app: Application) : AndroidViewModel(app) {
    val prefs = ServerPrefs(app)
    private val notifier = NotificationHelper(app)
    private val api = OrcaApiClient(prefs, viewModelScope, app)

    private val _uiState = MutableStateFlow(
        OrcaUiState(
            soundEnabled = prefs.soundEnabled,
            notificationsEnabled = prefs.notificationsEnabled,
            bgServiceEnabled = prefs.bgServiceEnabled,
            notifPermissionGranted = notifier.hasNotificationPermission(),
            pcHost = prefs.host,
            pcPort = prefs.port,
            lanUrl = prefs.lanUrl,
            remoteUrl = prefs.remoteUrl,
            activeUrl = prefs.httpBaseUrl(),
            activeEndpointLabel = prefs.endpointModeLabel(),
            isPaired = prefs.isPaired,
        )
    )
    val uiState: StateFlow<OrcaUiState> = _uiState.asStateFlow()
    val wsConnected: StateFlow<Boolean> = api.wsConnected

    var isAppInForeground: Boolean = true
        set(value) {
            field = value
            NotificationState.isAppInForeground = value
        }
    private var bootstrapJob: Job? = null
    private var openChatJob: Job? = null

    init {
        collectWsEvents()
        observeWsConnection()
        api.registerNetworkMonitor {
            syncEndpointState()
            syncBackgroundService()
        }
        api.startWebSocket()
        bootstrap()
        startStatusPolling()
        syncBackgroundService()
        if (!prefs.isPaired) {
            scanLanPcs()
        }
    }

    fun refreshNotifPermission() {
        _uiState.update { it.copy(notifPermissionGranted = notifier.hasNotificationPermission()) }
    }

    fun syncBackgroundService() {
        if (prefs.notificationsEnabled && prefs.bgServiceEnabled) {
            OrcaSyncService.start(getApplication())
        } else {
            OrcaSyncService.stop(getApplication())
        }
    }

    private fun observeWsConnection() {
        viewModelScope.launch {
            api.wsConnected.collect { connected ->
                if (!connected || bootstrapJob?.isActive == true) return@collect
                if (_uiState.value.characters.isEmpty() || _uiState.value.connectionError != null) {
                    bootstrap()
                } else {
                    reloadOpenChat()
                }
            }
        }
    }

    fun onAppResumed() {
        api.evictConnections()
        refreshNotifPermission()
        syncBackgroundService()
        if (
            bootstrapJob?.isActive != true &&
            (_uiState.value.characters.isEmpty() || _uiState.value.connectionError != null)
        ) {
            bootstrap()
        } else {
            reloadOpenChat()
        }
    }

    /** Catch up on messages missed while disconnected or in the background. */
    private fun reloadOpenChat() {
        val openId = _uiState.value.openChatCharacterId ?: return
        if (isAppInForeground) openCharacterChat(openId)
    }

    private fun startStatusPolling() {
        viewModelScope.launch {
            while (true) {
                delay(30_000)
                val cid = _uiState.value.openChatCharacterId ?: _uiState.value.activeCharacter?.id ?: continue
                runCatching { api.getStatus(cid) }.onSuccess { st ->
                    _uiState.update { it.copy(status = st) }
                }
            }
        }
    }

    private fun sortTalkList(list: List<CharacterProfile>): List<CharacterProfile> =
        list.sortedWith(
            compareByDescending<CharacterProfile> { it.lastMessageText.isNotEmpty() }
                .thenByDescending { it.lastMessageTime }
                .thenByDescending { it.isFavorite }
                .thenBy { it.id }
        )

    private fun collectWsEvents() {
        viewModelScope.launch {
            api.wsEvents.collect { ev ->
                when (ev) {
                    is WsEvent.InitState -> {
                        val oldRemote = _uiState.value.remoteUrl
                        _uiState.update {
                            it.copy(
                                status = ev.status,
                                isTyping = if (it.openChatCharacterId == ev.status.characterId) ev.status.typing else it.isTyping,
                                debugLogs = ev.logs,
                                characters = if (ev.characters.isNotEmpty()) ev.characters else it.characters,
                                // Another device may have switched the hub's active character.
                                activeCharacter = if (it.openChatCharacterId != null) {
                                    it.activeCharacter
                                } else {
                                    ev.activeCharacter ?: it.activeCharacter
                                },
                                loading = if (ev.characters.isNotEmpty()) false else it.loading,
                                connectionError = if (ev.characters.isNotEmpty()) null else it.connectionError,
                            )
                        }
                        if (ev.remoteUrl.isNotBlank() && ev.remoteUrl != oldRemote) {
                            syncEndpointState()
                            syncBackgroundService()
                        }
                    }
                    is WsEvent.RemoteUpdated -> {
                        val oldRemote = _uiState.value.remoteUrl
                        syncEndpointState()
                        syncBackgroundService()
                        if (ev.remoteUrl.isNotBlank() && ev.remoteUrl != oldRemote) {
                            showToast("🌐 外出先URLを自動更新しました")
                        }
                    }
                    is WsEvent.NewMessage -> {
                        val msg = ev.message
                        val openId = _uiState.value.openChatCharacterId
                        val currentRoomId = openId ?: _uiState.value.activeCharacter?.id
                        // While backgrounded the chat is not visible: keep it unread, otherwise the hub
                        // echoes "seen" and the notification is dismissed as soon as it is posted.
                        val isOpen = msg.characterId == openId && isAppInForeground

                        val targetChar = _uiState.value.characters.find { it.id == msg.characterId }
                        _uiState.update { st ->
                            val updatedChars = sortTalkList(
                                st.characters.map { c ->
                                    if (c.id == msg.characterId) {
                                        val nextUnread = when {
                                            isOpen -> 0
                                            msg.role == "assistant" -> ev.unreadCount ?: (c.unreadCount + 1)
                                            else -> c.unreadCount
                                        }
                                        c.copy(
                                            lastMessageText = msg.content,
                                            lastMessageTime = msg.createdAt,
                                            lastMessageRole = msg.role,
                                            lastMessageSenderName = msg.senderName,
                                            unreadCount = nextUnread,
                                            isTyping = if (msg.role == "assistant") false else c.isTyping,
                                        )
                                    } else c
                                }
                            )
                            val updatedMsgs = if (msg.characterId == currentRoomId && st.messages.none { it.id == msg.id }) {
                                st.messages + msg
                            } else st.messages
                            st.copy(characters = updatedChars, messages = updatedMsgs)
                        }

                        if (isOpen && msg.role == "assistant") {
                            viewModelScope.launch { runCatching { api.markCharacterSeen(msg.characterId) } }
                        }

                        if (msg.role == "assistant" && targetChar?.isMuted != true) {
                            val notify = prefs.notificationsEnabled && NotificationState.shouldNotify(msg.characterId)
                            if (notify) {
                                val roomName = targetChar?.name ?: msg.senderName.ifBlank { "OrcaTalk" }
                                val isGrp = targetChar?.isGroup == true
                                val sName = if (isGrp && msg.senderName.isNotBlank()) msg.senderName else roomName
                                val avImg = if (isGrp && msg.senderAvatarImage.isNotBlank()) {
                                    msg.senderAvatarImage
                                } else {
                                    targetChar?.avatarImage.orEmpty()
                                }
                                val avCol = if (isGrp && msg.senderAvatarColor.isNotBlank()) {
                                    msg.senderAvatarColor
                                } else {
                                    targetChar?.avatarColor ?: "#2391A6"
                                }
                                val avTxt = if (isGrp && msg.senderName.isNotBlank()) {
                                    msg.senderName.take(1)
                                } else {
                                    targetChar?.avatarText ?: roomName.take(1)
                                }
                                notifier.showMessageNotification(
                                    characterId = msg.characterId,
                                    roomName = roomName,
                                    senderName = sName,
                                    body = msg.content,
                                    avatarImage = avImg,
                                    avatarText = avTxt,
                                    avatarColor = avCol,
                                    isGroup = isGrp,
                                    playSound = _uiState.value.soundEnabled,
                                    messageId = msg.id,
                                )
                            } else if (_uiState.value.soundEnabled) {
                                notifier.playChime()
                            }
                        }
                    }
                    is WsEvent.ReadReceipt -> {
                        val currentRoomId = _uiState.value.openChatCharacterId ?: _uiState.value.activeCharacter?.id
                        if (ev.characterId == currentRoomId) {
                            val idSet = ev.messageIds.toSet()
                            _uiState.update { st ->
                                st.copy(
                                    messages = st.messages.map { m ->
                                        if (m.id in idSet) m.copy(isRead = true) else m
                                    }
                                )
                            }
                        }
                    }
                    is WsEvent.Typing -> {
                        _uiState.update { st ->
                            val updatedChars = st.characters.map { c ->
                                if (c.id == ev.characterId) c.copy(isTyping = ev.status) else c
                            }
                            val isCurrentRoom = ev.characterId == st.openChatCharacterId
                            val roomTyping = if (isCurrentRoom) ev.status else st.isTyping
                            st.copy(
                                characters = updatedChars,
                                isTyping = roomTyping,
                                typingSenderId = if (isCurrentRoom && ev.status) ev.senderCharacterId else if (isCurrentRoom) null else st.typingSenderId,
                                typingSenderName = if (isCurrentRoom && ev.status) ev.senderName else if (isCurrentRoom) "" else st.typingSenderName,
                            )
                        }
                    }
                    is WsEvent.CharacterSeen -> {
                        _uiState.update { st ->
                            st.copy(
                                characters = st.characters.map { c ->
                                    if (c.id == ev.characterId) c.copy(unreadCount = 0) else c
                                }
                            )
                        }
                    }
                    is WsEvent.CharactersUpdated -> {
                        viewModelScope.launch {
                            runCatching { api.listCharacters() }.onSuccess { list ->
                                _uiState.update { st ->
                                    st.copy(
                                        characters = sortTalkList(list),
                                        activeCharacter = list.find { it.id == st.activeCharacter?.id }
                                            ?: st.activeCharacter,
                                    )
                                }
                            }
                        }
                    }
                    is WsEvent.SettingsUpdated -> _uiState.update {
                        it.copy(settings = ev.settings, status = ev.status)
                    }
                    is WsEvent.SchedulesUpdated -> _uiState.update {
                        it.copy(schedules = ev.schedules, status = ev.status)
                    }
                    is WsEvent.HistoryCleared -> {
                        _uiState.update { st ->
                            val updatedChars = st.characters.map { c ->
                                if (c.id == ev.characterId) {
                                    c.copy(lastMessageText = "", lastMessageTime = "", unreadCount = 0)
                                } else c
                            }
                            val roomId = st.openChatCharacterId ?: st.activeCharacter?.id
                            val clearedMsgs = if (ev.characterId == roomId) emptyList() else st.messages
                            st.copy(characters = updatedChars, messages = clearedMsgs, isTyping = false)
                        }
                    }
                    is WsEvent.DebugLogAdded -> _uiState.update { st ->
                        st.copy(debugLogs = (st.debugLogs + ev.entry).takeLast(100))
                    }
                    is WsEvent.ErrorMsg -> {
                        _uiState.update { it.copy(isTyping = false) }
                        showToast(ev.message)
                    }
                }
            }
        }
    }

    fun showToast(msg: String) {
        _uiState.update { it.copy(toastMessage = msg) }
    }

    fun consumeToast() {
        _uiState.update { it.copy(toastMessage = null) }
    }

    fun bootstrap() {
        bootstrapJob?.cancel()
        bootstrapJob = viewModelScope.launch {
            _uiState.update { it.copy(loading = true, connectionError = null) }
            try {
                api.probeAndSelectEndpoint()
                syncEndpointState()
                val data = api.bootstrap()
                val presets = runCatching { api.listPresets() }.getOrDefault(emptyList())
                _uiState.update {
                    // Never swap the contents of an open chat for the hub's active character.
                    val keepOpenChat = it.openChatCharacterId != null &&
                        it.openChatCharacterId != data.activeCharacter?.id
                    it.copy(
                        loading = false,
                        connectionError = null,
                        activeCharacter = if (keepOpenChat) it.activeCharacter else data.activeCharacter,
                        characters = data.characters,
                        presets = presets,
                        messages = if (keepOpenChat) it.messages else data.messages,
                        settings = data.settings,
                        schedules = data.schedules,
                        lore = if (keepOpenChat) it.lore else data.lore,
                        status = if (keepOpenChat) it.status else data.status,
                        debugLogs = data.debugLogs,
                        isTyping = if (keepOpenChat) it.isTyping else data.status.typing,
                    )
                }
                reloadOpenChat()
                val oldRemote = _uiState.value.remoteUrl
                syncEndpointState()
                if (data.remoteUrl.isNotBlank() && data.remoteUrl != oldRemote) {
                    syncBackgroundService()
                }
            } catch (ce: CancellationException) {
                throw ce
            } catch (err: Exception) {
                val msgText = err.message.orEmpty()
                val isAuthErr = msgText.contains("401")
                if (!isAuthErr) {
                    val fallbackChars = runCatching { api.listCharacters() }.getOrNull()
                    if (!fallbackChars.isNullOrEmpty()) {
                        _uiState.update {
                            it.copy(
                                loading = false,
                                connectionError = null,
                                characters = fallbackChars,
                                activeCharacter = it.activeCharacter
                                    ?: fallbackChars.firstOrNull { c -> c.isActive }
                                    ?: fallbackChars.first(),
                            )
                        }
                        return@launch
                    }
                }
                val hint = if (isAuthErr) {
                    "認証が必要です。PCとペアリングしてください。"
                } else {
                    "PCハブ (${prefs.httpBaseUrl()}) に接続できません: ${msgText.take(80)}"
                }
                _uiState.update {
                    it.copy(
                        loading = false,
                        connectionError = hint,
                    )
                }
                scanLanPcs()
            }
        }
    }

    private fun syncEndpointState() {
        _uiState.update {
            it.copy(
                pcHost = prefs.host,
                pcPort = prefs.port,
                lanUrl = prefs.lanUrl,
                remoteUrl = prefs.remoteUrl,
                activeUrl = prefs.httpBaseUrl(),
                activeEndpointLabel = prefs.endpointModeLabel(),
                isPaired = prefs.isPaired,
            )
        }
    }

    fun scanLanPcs() {
        if (_uiState.value.isDiscovering) return
        viewModelScope.launch {
            _uiState.update { it.copy(isDiscovering = true) }
            val pcs = runCatching { discoverPcOnLan(1500L) }.getOrDefault(emptyList())
            _uiState.update { it.copy(discoveredPcs = pcs, isDiscovering = false) }
        }
    }

    fun quickPairWithDiscoveredPc(pc: DiscoveredPc) {
        viewModelScope.launch {
            runCatching {
                val devName = "${android.os.Build.MANUFACTURER} ${android.os.Build.MODEL}".trim()
                api.claimQuickLanPairing(
                    lanUrl = pc.lanUrl,
                    remoteUrl = pc.remoteUrl,
                    deviceName = devName,
                )
            }.onSuccess {
                syncEndpointState()
                api.restartWebSocket()
                syncBackgroundService()
                bootstrap()
                showToast("🔒 ${pc.pcName} と接続しました！")
            }.onFailure { err ->
                showToast(err.message ?: "ワンタップ接続に失敗しました")
                scanLanPcs()
            }
        }
    }

    fun pairWithQrPayload(raw: String) {
        val parsed = PairingPayload.parse(raw)
        if (parsed == null) {
            showToast("無効なペアリングQRコードです")
            return
        }
        viewModelScope.launch {
            runCatching {
                val devName = "${android.os.Build.MANUFACTURER} ${android.os.Build.MODEL}".trim()
                api.claimPairing(
                    lanUrl = parsed.lanUrl,
                    remoteUrl = parsed.remoteUrl,
                    code = parsed.code,
                    secret = parsed.secret,
                    deviceName = devName,
                )
            }.onSuccess {
                syncEndpointState()
                api.restartWebSocket()
                bootstrap()
                showToast("🔒 ペアリング完了！(${prefs.endpointModeLabel()})")
            }.onFailure { err ->
                showToast("ペアリング失敗: ${err.message}")
            }
        }
    }

    fun pairWithManualCode(serverUrl: String, code: String) {
        val cleanUrl = ServerPrefs.normalizeUrl(serverUrl)
        val isHttps = cleanUrl.startsWith("https://", ignoreCase = true)
        viewModelScope.launch {
            runCatching {
                val devName = "${android.os.Build.MANUFACTURER} ${android.os.Build.MODEL}".trim()
                api.claimPairing(
                    lanUrl = if (!isHttps) cleanUrl else prefs.lanUrl,
                    remoteUrl = if (isHttps) cleanUrl else prefs.remoteUrl,
                    code = code,
                    secret = null,
                    deviceName = devName,
                )
            }.onSuccess {
                syncEndpointState()
                api.restartWebSocket()
                bootstrap()
                showToast("🔒 認証トークンを取得しました")
            }.onFailure { err ->
                showToast("コード認証失敗: ${err.message}")
            }
        }
    }

    fun updateEndpoints(lanUrl: String, remoteUrl: String) {
        prefs.lanUrl = lanUrl
        prefs.remoteUrl = remoteUrl
        prefs.activeUrl = lanUrl.ifBlank { remoteUrl }
        syncEndpointState()
        api.restartWebSocket()
        bootstrap()
    }

    fun clearPairing() {
        prefs.clearPairing()
        syncEndpointState()
        showToast("端末ペアリングを解除しました")
    }

    fun testAndSwitchEndpoint() {
        viewModelScope.launch {
            val before = prefs.httpBaseUrl()
            val selected = runCatching { api.probeAndSelectEndpoint() }.getOrDefault(before)
            syncEndpointState()
            syncBackgroundService()
            if (selected != before) {
                api.restartWebSocket()
            }
            val ok = runCatching { api.checkHealth(selected) }.getOrDefault(false)
            if (ok) {
                showToast("${prefs.endpointModeLabel()} に接続OK ($selected)")
            } else {
                showToast("⚠️ 接続先 ($selected) に応答がありません")
            }
        }
    }

    fun updateServerAddress(host: String, port: Int) {
        prefs.host = host
        prefs.port = port
        syncEndpointState()
        api.restartWebSocket()
        bootstrap()
    }

    fun openCharacterChat(characterId: Int) {
        NotificationState.openChatCharacterId = characterId
        notifier.cancelRoomNotification(characterId)
        val cachedChar = _uiState.value.characters.find { it.id == characterId }
            ?: _uiState.value.activeCharacter?.takeIf { it.id == characterId }
        val sameAsCurrent = _uiState.value.activeCharacter?.id == characterId && _uiState.value.messages.isNotEmpty()

        // Navigate into ChatScreen immediately so tapping a row is always responsive
        _uiState.update { ui ->
            val updatedChars = ui.characters.map { c ->
                if (c.id == characterId) c.copy(unreadCount = 0) else c
            }
            ui.copy(
                openChatCharacterId = characterId,
                activeCharacter = cachedChar ?: ui.activeCharacter,
                characters = updatedChars,
                messages = if (sameAsCurrent) ui.messages else emptyList(),
                chatLoading = true,
                chatError = null,
            )
        }

        openChatJob?.cancel()
        openChatJob = viewModelScope.launch {
            runCatching { api.activateCharacter(characterId) }
                .onSuccess { res ->
                    syncEndpointState()
                    _uiState.update { ui ->
                        val updatedChars = ui.characters.map { c ->
                            if (c.id == characterId) c.copy(unreadCount = 0) else c
                        }
                        ui.copy(
                            activeCharacter = res.character,
                            characters = updatedChars,
                            messages = res.messages,
                            lore = res.lore,
                            status = res.status,
                            isTyping = res.status.typing,
                            chatLoading = false,
                            chatError = null,
                        )
                    }
                }
                .onFailure { err ->
                    if (err is CancellationException) throw err
                    _uiState.update { ui ->
                        ui.copy(
                            chatLoading = false,
                            chatError = "トークの読み込みに失敗しました (${err.message ?: "接続エラー"})",
                        )
                    }
                }
        }
    }

    fun selectCharacterForEdit(characterId: Int) {
        viewModelScope.launch {
            runCatching { api.activateCharacter(characterId) }
                .onSuccess { res ->
                    _uiState.update {
                        it.copy(
                            activeCharacter = res.character,
                            messages = res.messages,
                            lore = res.lore,
                            status = res.status,
                        )
                    }
                }
        }
    }

    fun closeCharacterChat() {
        NotificationState.openChatCharacterId = null
        _uiState.update {
            it.copy(
                openChatCharacterId = null,
                chatLoading = false,
                chatError = null,
                isTyping = false,
                typingSenderId = null,
                typingSenderName = "",
            )
        }
    }

    fun sendMessage(text: String) {
        val clean = text.trim()
        val cid = _uiState.value.openChatCharacterId ?: _uiState.value.activeCharacter?.id ?: return
        if (clean.isEmpty()) return

        _uiState.update { it.copy(failedDraft = null) }
        if (api.sendChatOverWs(cid, clean)) return
        viewModelScope.launch {
            runCatching { api.sendMessageHttp(cid, clean) }
                .onFailure { err ->
                    _uiState.update { it.copy(failedDraft = clean) }
                    showToast("送信失敗: ${err.message}")
                }
        }
    }

    fun createCharacter(name: String, subtitle: String = "よろしくね！", persona: String = "") {
        if (name.isBlank()) return
        viewModelScope.launch {
            val profile = CharacterProfile(
                id = 0,
                name = name.trim(),
                subtitle = subtitle.trim().ifBlank { "よろしくね！" },
                userName = "あなた",
                persona = persona.trim().ifBlank {
                    "${name.trim()}として親しみやすいチャット口調で自然に会話する。"
                },
            )
            runCatching { api.createCharacter(profile, activate = true) }
                .onSuccess { created ->
                    bootstrap()
                    showToast("「${created.name}」を追加しました")
                }
                .onFailure { showToast("作成失敗: ${it.message}") }
        }
    }

    fun createGroup(name: String, subtitle: String = "", memberIds: List<Int>) {
        if (name.isBlank() || memberIds.size < 2) {
            showToast("グループ名と2人以上のメンバーを指定してください")
            return
        }
        viewModelScope.launch {
            runCatching { api.createGroup(name.trim(), subtitle.trim(), memberIds, activate = true) }
                .onSuccess { created ->
                    bootstrap()
                    showToast("グループ「${created.name}」を作成しました")
                }
                .onFailure { showToast("グループ作成失敗: ${it.message}") }
        }
    }

    fun importPreset(index: Int) {
        viewModelScope.launch {
            runCatching { api.importPreset(index) }
                .onSuccess { created ->
                    val list = runCatching { api.listCharacters() }.getOrDefault(_uiState.value.characters)
                    _uiState.update { it.copy(characters = list) }
                    showToast("「${created.name}」を追加しました")
                }
                .onFailure { showToast("追加失敗: ${it.message}") }
        }
    }

    fun toggleCharacterFlag(characterId: Int, field: String, value: Boolean) {
        viewModelScope.launch {
            runCatching { api.patchCharacterFlags(characterId, JSONObject().put(field, value)) }
                .onSuccess { updated ->
                    _uiState.update { st ->
                        val nextChars = sortTalkList(
                            st.characters.map { c ->
                                if (c.id == characterId) {
                                    c.copy(
                                        isFavorite = updated.isFavorite,
                                        isMuted = updated.isMuted,
                                        proactiveEnabled = updated.proactiveEnabled,
                                        groupTag = updated.groupTag,
                                    )
                                } else c
                            }
                        )
                        val nextActive = if (st.activeCharacter?.id == characterId) updated else st.activeCharacter
                        st.copy(characters = nextChars, activeCharacter = nextActive)
                    }
                }
                .onFailure { showToast("更新失敗: ${it.message}") }
        }
    }

    fun updateCharacter(profile: CharacterProfile) {
        viewModelScope.launch {
            runCatching { api.updateCharacter(profile) }
                .onSuccess { updated ->
                    _uiState.update { st ->
                        st.copy(
                            activeCharacter = if (st.activeCharacter?.id == updated.id) updated else st.activeCharacter,
                            characters = st.characters.map { c ->
                                if (c.id == updated.id) {
                                    updated.copy(
                                        unreadCount = c.unreadCount,
                                        isTyping = c.isTyping,
                                        lastMessageText = c.lastMessageText,
                                        lastMessageTime = c.lastMessageTime,
                                        lastMessageRole = c.lastMessageRole,
                                    )
                                } else c
                            },
                        )
                    }
                    showToast("キャラクター設定を保存しました")
                }
                .onFailure { showToast("保存失敗: ${it.message}") }
        }
    }

    fun deleteCharacter(characterId: Int? = null) {
        val targetId = characterId ?: _uiState.value.activeCharacter?.id ?: return
        if (_uiState.value.characters.size <= 1) {
            showToast("最後のキャラクターは削除できません")
            return
        }
        viewModelScope.launch {
            runCatching { api.deleteCharacter(targetId) }
                .onSuccess {
                    if (_uiState.value.openChatCharacterId == targetId) {
                        _uiState.update { it.copy(openChatCharacterId = null) }
                    }
                    bootstrap()
                    showToast("削除しました")
                }
                .onFailure { showToast("削除失敗: ${it.message}") }
        }
    }

    fun clearHistory(characterId: Int? = null) {
        val cid = characterId ?: _uiState.value.openChatCharacterId ?: _uiState.value.activeCharacter?.id ?: return
        viewModelScope.launch {
            runCatching { api.clearMessages(cid) }
                .onFailure { showToast("履歴削除失敗: ${it.message}") }
        }
    }

    fun toggleSound() {
        val next = !_uiState.value.soundEnabled
        prefs.soundEnabled = next
        _uiState.update { it.copy(soundEnabled = next) }
        showToast(if (next) "着信音 ON" else "着信音 OFF")
    }

    fun toggleNotifications() {
        val next = !_uiState.value.notificationsEnabled
        prefs.notificationsEnabled = next
        _uiState.update { it.copy(notificationsEnabled = next) }
        syncBackgroundService()
        showToast(if (next) "メッセージ通知 ON" else "メッセージ通知 OFF")
    }

    fun toggleBgService() {
        val next = !_uiState.value.bgServiceEnabled
        prefs.bgServiceEnabled = next
        _uiState.update { it.copy(bgServiceEnabled = next) }
        syncBackgroundService()
        showToast(if (next) "バックグラウンド受信 ON" else "バックグラウンド受信 OFF")
    }

    fun sendTestNotification() {
        refreshNotifPermission()
        val target = _uiState.value.activeCharacter ?: _uiState.value.characters.firstOrNull()
        val ok = notifier.showTestNotification(target)
        if (ok) {
            showToast("🔔 テスト通知を送信しました（通知バーを確認してください）")
        } else {
            showToast("⚠️ Androidの通知権限が許可されていません")
        }
    }

    fun toggleDebugMode() {
        val next = !_uiState.value.settings.debugFastMode
        updateSettingsPatch(JSONObject().put("debug_fast_mode", next))
    }

    fun startBoost(
        durationMinutes: Int = 30,
        characterId: Int? = null,
        intervalMinutes: Double = 1.0,
        fireImmediately: Boolean = true,
    ) {
        viewModelScope.launch {
            runCatching { api.startBoost(durationMinutes, characterId, intervalMinutes, fireImmediately) }
                .onSuccess { (settings, status) ->
                    _uiState.update { it.copy(settings = settings, status = status) }
                    showToast("🔥 おしゃべりブースト開始（${durationMinutes}分間）")
                }
                .onFailure { showToast("ブースト開始失敗: ${it.message}") }
        }
    }

    fun stopBoost() {
        viewModelScope.launch {
            runCatching { api.stopBoost() }
                .onSuccess { (settings, status) ->
                    _uiState.update { it.copy(settings = settings, status = status) }
                    showToast("おしゃべりブーストを停止しました")
                }
                .onFailure { showToast("停止失敗: ${it.message}") }
        }
    }

    fun updateSettingsPatch(patch: JSONObject) {
        viewModelScope.launch {
            runCatching { api.updateSettings(patch) }
                .onSuccess { (settings, status) ->
                    _uiState.update { it.copy(settings = settings, status = status) }
                    showToast("設定を保存しました")
                }
                .onFailure { showToast("設定保存失敗: ${it.message}") }
        }
    }

    fun updateSchedules(schedules: Map<String, List<ScheduleSlot>>) {
        viewModelScope.launch {
            runCatching { api.updateSchedules(schedules) }
                .onSuccess { (updated, status) ->
                    _uiState.update { it.copy(schedules = updated, status = status) }
                    showToast("スケジュールを保存しました")
                }
                .onFailure { showToast("保存失敗: ${it.message}") }
        }
    }

    fun resetSchedules() {
        viewModelScope.launch {
            runCatching { api.resetSchedules() }
                .onSuccess { (updated, status) ->
                    _uiState.update { it.copy(schedules = updated, status = status) }
                    showToast("デフォルトスケジュールに戻しました")
                }
                .onFailure { showToast("初期化失敗: ${it.message}") }
        }
    }

    fun saveLore(entry: LoreEntry) {
        viewModelScope.launch {
            val result = if (entry.id == 0) {
                runCatching { api.createLore(entry) }
            } else {
                runCatching { api.updateLore(entry) }
            }
            result.onSuccess {
                val list = runCatching { api.listLore(entry.characterId) }.getOrDefault(_uiState.value.lore)
                _uiState.update { it.copy(lore = list) }
                showToast("背景知識を保存しました")
            }.onFailure { showToast("Lore保存失敗: ${it.message}") }
        }
    }

    fun deleteLore(loreId: Int) {
        val cid = _uiState.value.activeCharacter?.id ?: return
        viewModelScope.launch {
            runCatching { api.deleteLore(loreId) }
                .onSuccess {
                    val list = runCatching { api.listLore(cid) }.getOrDefault(emptyList())
                    _uiState.update { it.copy(lore = list) }
                    showToast("背景知識を削除しました")
                }
        }
    }

    fun searchLore(query: String, onResult: (List<RagHit>) -> Unit) {
        val cid = _uiState.value.activeCharacter?.id ?: return
        viewModelScope.launch {
            runCatching { api.searchLore(cid, query) }
                .onSuccess(onResult)
                .onFailure { showToast("検索失敗: ${it.message}") }
        }
    }

    fun testLlm(onResult: (String) -> Unit) {
        viewModelScope.launch {
            runCatching { api.testLlm() }
                .onSuccess(onResult)
                .onFailure { onResult("❌ 接続失敗: ${it.message}") }
        }
    }

    fun triggerProactive(mode: String = "initial", targetCharacterId: Int? = null) {
        val cid = targetCharacterId ?: _uiState.value.openChatCharacterId ?: _uiState.value.activeCharacter?.id ?: return
        viewModelScope.launch {
            showToast("自発メッセージ生成中...")
            runCatching { api.triggerProactive(cid, mode) }
                .onSuccess { count ->
                    if (count == 0) showToast("メッセージが生成されませんでした（llama-serverを確認）")
                    runCatching { api.getStatus(cid) }.onSuccess { st ->
                        _uiState.update { it.copy(status = st) }
                    }
                }
                .onFailure { showToast("発火エラー: ${it.message}") }
        }
    }

    fun refreshDebugLogs() {
        viewModelScope.launch {
            runCatching { api.getDebugLogs() }.onSuccess { logs ->
                _uiState.update { it.copy(debugLogs = logs) }
            }
        }
    }

    fun openAttachment(attachment: AttachmentInfo) {
        _uiState.update {
            it.copy(
                viewingAttachment = attachment,
                viewingAttachmentContent = null,
                viewingAttachmentLoading = true,
                viewingAttachmentError = null,
            )
        }
        viewModelScope.launch {
            runCatching { api.getAttachmentContent(attachment.id) }
                .onSuccess { (info, content) ->
                    _uiState.update {
                        it.copy(
                            viewingAttachment = info,
                            viewingAttachmentContent = content,
                            viewingAttachmentLoading = false,
                        )
                    }
                }
                .onFailure { exc ->
                    _uiState.update {
                        it.copy(
                            viewingAttachmentLoading = false,
                            viewingAttachmentError = exc.message ?: "読み込みに失敗しました",
                        )
                    }
                }
        }
    }

    fun closeAttachmentViewer() {
        _uiState.update {
            it.copy(
                viewingAttachment = null,
                viewingAttachmentContent = null,
                viewingAttachmentLoading = false,
                viewingAttachmentError = null,
            )
        }
    }

    override fun onCleared() {
        api.unregisterNetworkMonitor()
        api.stopWebSocket()
        super.onCleared()
    }
}
