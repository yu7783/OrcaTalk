package com.orcatalk.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.ScrollableTabRow
import androidx.compose.material3.Switch
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.orcatalk.app.data.CharacterProfile
import com.orcatalk.app.data.DiscoveredPc
import com.orcatalk.app.data.LoreEntry
import com.orcatalk.app.data.RagHit
import com.orcatalk.app.data.ScheduleSlot
import com.orcatalk.app.ui.theme.OrcaBg
import com.orcatalk.app.ui.theme.OrcaAccent
import com.orcatalk.app.ui.theme.OrcaSurface
import com.orcatalk.app.ui.theme.OrcaSurfaceElevated
import com.orcatalk.app.ui.theme.OrcaTextPrimary
import com.orcatalk.app.ui.theme.OrcaTextSecondary
import org.json.JSONObject

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    state: OrcaUiState,
    initialTab: Int,
    showBackButton: Boolean = true,
    onBack: () -> Unit,
    onReconnectHost: (String, Int) -> Unit,
    onUpdateSettings: (JSONObject) -> Unit,
    onUpdateSchedules: (Map<String, List<ScheduleSlot>>) -> Unit,
    onResetSchedules: () -> Unit,
    onSelectCharacter: (Int) -> Unit,
    onUpdateCharacter: (CharacterProfile) -> Unit,
    onCreateCharacter: (String) -> Unit,
    onDeleteCharacter: () -> Unit,
    onSaveLore: (LoreEntry) -> Unit,
    onDeleteLore: (Int) -> Unit,
    onSearchLore: (String, (List<RagHit>) -> Unit) -> Unit,
    onTestLlm: ((String) -> Unit) -> Unit,
    onTriggerProactive: (String, Int?) -> Unit,
    onRefreshLogs: () -> Unit,
    onToggleSound: () -> Unit,
    onToggleNotifications: () -> Unit,
    onToggleBgService: () -> Unit,
    onSendTestNotification: () -> Unit,
    onOpenNotifSettings: () -> Unit,
    onScanLan: () -> Unit,
    onQuickPair: (DiscoveredPc) -> Unit,
    onPairQr: (String) -> Unit,
    onPairManualCode: (String, String) -> Unit,
    onSaveEndpoints: (String, String) -> Unit,
    onClearPairing: () -> Unit,
    onTestSwitchEndpoint: () -> Unit = {},
) {
    var selectedTab by remember(initialTab) { mutableIntStateOf(initialTab) }
    val tabTitles = listOf("接続・LLM", "キャラ", "RAG", "スケジュール", "詳細")

    Scaffold(
        containerColor = OrcaBg,
        topBar = {
            Column(modifier = Modifier.statusBarsPadding()) {
                TopAppBar(
                    colors = TopAppBarDefaults.topAppBarColors(
                        containerColor = OrcaSurface,
                        titleContentColor = OrcaTextPrimary,
                    ),
                    navigationIcon = {
                        if (showBackButton) {
                            IconButton(onClick = onBack) {
                                Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "戻る", tint = OrcaTextPrimary)
                            }
                        }
                    },
                    title = { Text("設定", fontWeight = FontWeight.ExtraBold, fontSize = 18.sp) },
                )
                ScrollableTabRow(
                    selectedTabIndex = selectedTab,
                    containerColor = OrcaSurface,
                    contentColor = OrcaAccent,
                    edgePadding = 8.dp,
                ) {
                    tabTitles.forEachIndexed { idx, title ->
                        Tab(
                            selected = selectedTab == idx,
                            onClick = { selectedTab = idx },
                            text = {
                                Text(
                                    title,
                                    color = if (selectedTab == idx) OrcaAccent else OrcaTextSecondary,
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 13.sp,
                                )
                            },
                        )
                    }
                }
            }
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            when (selectedTab) {
                0 -> LlmAndServerTab(
                    state,
                    onReconnectHost,
                    onUpdateSettings,
                    onTestLlm,
                    onScanLan,
                    onQuickPair,
                    onPairQr,
                    onPairManualCode,
                    onSaveEndpoints,
                    onClearPairing,
                    onTestSwitchEndpoint,
                )
                1 -> CharacterTab(state, onSelectCharacter, onUpdateCharacter, onCreateCharacter, onDeleteCharacter)
                2 -> RagTab(state, onSelectCharacter, onUpdateSettings, onSaveLore, onDeleteLore, onSearchLore)
                3 -> ScheduleTab(state, onUpdateSchedules, onResetSchedules, onUpdateSettings)
                4 -> DebugTab(
                    state,
                    onUpdateSettings,
                    onTriggerProactive,
                    onRefreshLogs,
                    onToggleSound,
                    onToggleNotifications,
                    onToggleBgService,
                    onSendTestNotification,
                    onOpenNotifSettings,
                )
            }
        }
    }
}

@Composable
private fun SectionCard(title: String, content: @Composable () -> Unit) {
    Card(
        colors = CardDefaults.cardColors(containerColor = OrcaSurface),
        shape = RoundedCornerShape(14.dp),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, color = OrcaTextPrimary, fontWeight = FontWeight.ExtraBold, fontSize = 14.sp)
            content()
        }
    }
}

@Composable
private fun CharacterSelectorStrip(
    characters: List<CharacterProfile>,
    activeId: Int?,
    onSelect: (Int) -> Unit,
) {
    LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        items(characters, key = { it.id }) { c ->
            FilterChip(
                selected = c.id == activeId,
                onClick = { onSelect(c.id) },
                label = { Text(c.name, fontSize = 12.sp, fontWeight = FontWeight.Bold) },
            )
        }
    }
}

@Composable
private fun LlmAndServerTab(
    state: OrcaUiState,
    onReconnectHost: (String, Int) -> Unit,
    onUpdateSettings: (JSONObject) -> Unit,
    onTestLlm: ((String) -> Unit) -> Unit,
    onScanLan: () -> Unit,
    onQuickPair: (DiscoveredPc) -> Unit,
    onPairQr: (String) -> Unit,
    onPairManualCode: (String, String) -> Unit,
    onSaveEndpoints: (String, String) -> Unit,
    onClearPairing: () -> Unit,
    onTestSwitchEndpoint: () -> Unit = {},
) {
    var pcHost by remember(state.pcHost) { mutableStateOf(state.pcHost) }
    var pcPort by remember(state.pcPort) { mutableStateOf(state.pcPort.toString()) }
    var showPairing by remember { mutableStateOf(false) }
    var showManualIp by remember { mutableStateOf(false) }

    val s = state.settings
    var llmUrl by remember(s) { mutableStateOf(s.llmBaseUrl) }
    var llmModel by remember(s) { mutableStateOf(s.llmModel) }
    var temp by remember(s) { mutableStateOf(s.temperature.toString()) }
    var minP by remember(s) { mutableStateOf(s.minP.toString()) }
    var repPen by remember(s) { mutableStateOf(s.repeatPenalty.toString()) }
    var presPen by remember(s) { mutableStateOf(s.presencePenalty.toString()) }
    var maxTok by remember(s) { mutableStateOf(s.maxTokens.toString()) }
    var histLim by remember(s) { mutableStateOf(s.historyLimit.toString()) }
    var testResult by remember { mutableStateOf("") }

    SectionCard("PCハブ接続・ペアリング") {
        Text(
            text = "${if (state.isPaired) "🔒 ペアリング済" else "⚠️ 未ペアリング"} | ${state.activeEndpointLabel} (${state.activeUrl})",
            color = if (state.isPaired) OrcaAccent else Color(0xFFF59E0B),
            fontSize = 12.sp,
            fontWeight = FontWeight.Bold,
        )
        Text(
            text = "外出先URL: ${state.remoteUrl.ifBlank { "未登録（自宅Wi-FiでPCに繋ぐと自動同期）" }}",
            color = if (state.remoteUrl.isNotBlank()) OrcaAccent else OrcaTextSecondary,
            fontSize = 11.sp,
        )
        Button(
            onClick = { showPairing = true },
            colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
            modifier = Modifier.fillMaxWidth(),
        ) { Text("⚡ ワンタップ接続 / QRペアリング", color = Color.White, fontWeight = FontWeight.Bold) }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            OutlinedButton(onClick = onTestSwitchEndpoint, modifier = Modifier.weight(1f)) {
                Text("🔄 自動切替テスト", color = OrcaTextPrimary, fontSize = 11.5.sp)
            }
            OutlinedButton(onClick = { showManualIp = !showManualIp }) {
                Text(if (showManualIp) "▲ 手動IP閉じる" else "▼ 手動IP", color = OrcaTextSecondary, fontSize = 11.5.sp)
            }
        }
        if (showManualIp) {
            OutlinedTextField(value = pcHost, onValueChange = { pcHost = it }, label = { Text("自宅LAN IP") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(value = pcPort, onValueChange = { pcPort = it }, label = { Text("ポート") }, modifier = Modifier.fillMaxWidth())
            OutlinedButton(
                onClick = { onReconnectHost(pcHost, pcPort.toIntOrNull() ?: 8000) },
            ) { Text("このIPで再接続", color = OrcaTextPrimary) }
        }
    }

    if (showPairing) {
        PairingAndConnectionDialog(
            state = state,
            onDismiss = { showPairing = false },
            onScanLan = onScanLan,
            onQuickPair = onQuickPair,
            onPairQr = onPairQr,
            onPairManualCode = onPairManualCode,
            onSaveEndpoints = onSaveEndpoints,
            onClearPairing = onClearPairing,
            onTestSwitchEndpoint = onTestSwitchEndpoint,
        )
    }

    SectionCard("llama-server ＆ サンプラー設定") {
        OutlinedTextField(value = llmUrl, onValueChange = { llmUrl = it }, label = { Text("llama-server Base URL") }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = llmModel, onValueChange = { llmModel = it }, label = { Text("モデル名（空欄可）") }, modifier = Modifier.fillMaxWidth())
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(value = temp, onValueChange = { temp = it }, label = { Text("temperature") }, modifier = Modifier.weight(1f))
            OutlinedTextField(value = minP, onValueChange = { minP = it }, label = { Text("min_p") }, modifier = Modifier.weight(1f))
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(value = repPen, onValueChange = { repPen = it }, label = { Text("repeat_penalty") }, modifier = Modifier.weight(1f))
            OutlinedTextField(value = presPen, onValueChange = { presPen = it }, label = { Text("presence_penalty") }, modifier = Modifier.weight(1f))
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(value = maxTok, onValueChange = { maxTok = it }, label = { Text("max_tokens") }, modifier = Modifier.weight(1f))
            OutlinedTextField(value = histLim, onValueChange = { histLim = it }, label = { Text("履歴送信数") }, modifier = Modifier.weight(1f))
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(
                onClick = {
                    onUpdateSettings(JSONObject().apply {
                        put("llm_base_url", llmUrl.trim())
                        put("llm_model", llmModel.trim())
                        put("temperature", temp.toDoubleOrNull() ?: 0.80)
                        put("min_p", minP.toDoubleOrNull() ?: 0.05)
                        put("repeat_penalty", repPen.toDoubleOrNull() ?: 1.05)
                        put("presence_penalty", presPen.toDoubleOrNull() ?: 0.15)
                        put("max_tokens", maxTok.toIntOrNull() ?: 256)
                        put("history_limit", histLim.toIntOrNull() ?: 20)
                    })
                },
                colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
            ) { Text("LLM設定を保存", color = Color.White) }

            OutlinedButton(onClick = {
                testResult = "確認中..."
                onTestLlm { testResult = it }
            }) { Text("🔌 接続テスト") }
        }
        if (testResult.isNotBlank()) {
            Text(testResult, fontSize = 12.sp, fontWeight = FontWeight.Bold, color = OrcaTextPrimary)
        }
    }
}

@Composable
private fun ScheduleTab(
    state: OrcaUiState,
    onUpdateSchedules: (Map<String, List<ScheduleSlot>>) -> Unit,
    onResetSchedules: () -> Unit,
    onUpdateSettings: (JSONObject) -> Unit,
) {
    val editable = remember(state.schedules) {
        mutableStateMapOf<String, List<ScheduleSlot>>().apply {
            state.schedules.forEach { (k, v) -> put(k, v.toList()) }
        }
    }

    val groupLabels = listOf(
        "weekday" to "月〜金（平日）05:00〜29:00",
        "saturday" to "土曜日 05:00〜29:00",
        "sunday" to "日曜日 (24:00〜29:00 = 日曜深夜)",
    )

    SectionCard("曜日×時間帯別 活動スケジュール") {
        groupLabels.forEach { (key, title) ->
            val slots = editable[key].orEmpty()
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(title, color = OrcaTextPrimary, fontWeight = FontWeight.Bold, fontSize = 13.sp)
                OutlinedButton(onClick = {
                    editable[key] = slots + ScheduleSlot("12:00", "13:00", "Medium", "新規", "")
                }) { Text("＋追加", fontSize = 11.sp) }
            }
            slots.forEachIndexed { idx, slot ->
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(OrcaSurfaceElevated, RoundedCornerShape(10.dp))
                        .padding(8.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                        OutlinedTextField(
                            value = slot.start,
                            onValueChange = { v ->
                                editable[key] = slots.toMutableList().apply { set(idx, slot.copy(start = v)) }
                            },
                            label = { Text("開始") },
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedTextField(
                            value = slot.end,
                            onValueChange = { v ->
                                editable[key] = slots.toMutableList().apply { set(idx, slot.copy(end = v)) }
                            },
                            label = { Text("終了") },
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedButton(onClick = {
                            editable[key] = slots.toMutableList().apply { removeAt(idx) }
                        }) { Text("削除", fontSize = 11.sp) }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        listOf("High", "Medium", "Low").forEach { lvl ->
                            FilterChip(
                                selected = slot.level == lvl,
                                onClick = {
                                    editable[key] = slots.toMutableList().apply { set(idx, slot.copy(level = lvl)) }
                                },
                                label = { Text(lvl, fontSize = 11.sp) },
                            )
                        }
                    }
                    OutlinedTextField(
                        value = slot.context,
                        onValueChange = { v ->
                            editable[key] = slots.toMutableList().apply { set(idx, slot.copy(context = v)) }
                        },
                        label = { Text("時間帯コンテキスト") },
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(
                onClick = { onUpdateSchedules(editable.toMap()) },
                colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
            ) { Text("スケジュール保存", color = Color.White) }
            OutlinedButton(onClick = onResetSchedules) { Text("初期化") }
        }
    }

    val s = state.settings
    var proEnabled by remember(s) { mutableStateOf(s.proactiveEnabled) }
    var cooldown by remember(s) { mutableStateOf(s.proactiveCooldownMinutes.toString()) }
    var pHigh by remember(s) { mutableStateOf(s.proactiveProbHigh.toString()) }
    var pMed by remember(s) { mutableStateOf(s.proactiveProbMedium.toString()) }
    var pLow by remember(s) { mutableStateOf(s.proactiveProbLow.toString()) }

    SectionCard("自発メッセージ確率・クールダウン") {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
            Text("自発メッセージを有効にする", fontSize = 13.sp, color = OrcaTextPrimary)
            Switch(checked = proEnabled, onCheckedChange = { proEnabled = it })
        }
        OutlinedTextField(value = cooldown, onValueChange = { cooldown = it }, label = { Text("クールダウン（分）") }, modifier = Modifier.fillMaxWidth())
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            OutlinedTextField(value = pHigh, onValueChange = { pHigh = it }, label = { Text("High確率") }, modifier = Modifier.weight(1f))
            OutlinedTextField(value = pMed, onValueChange = { pMed = it }, label = { Text("Med確率") }, modifier = Modifier.weight(1f))
            OutlinedTextField(value = pLow, onValueChange = { pLow = it }, label = { Text("Low確率") }, modifier = Modifier.weight(1f))
        }
        Button(
            onClick = {
                onUpdateSettings(JSONObject().apply {
                    put("proactive_enabled", proEnabled)
                    put("proactive_cooldown_minutes", cooldown.toIntOrNull() ?: 75)
                    put("proactive_prob_high", pHigh.toDoubleOrNull() ?: 0.28)
                    put("proactive_prob_medium", pMed.toDoubleOrNull() ?: 0.14)
                    put("proactive_prob_low", pLow.toDoubleOrNull() ?: 0.03)
                })
            },
            colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
        ) { Text("能動設定を保存", color = Color.White) }
    }
}

@Composable
private fun CharacterTab(
    state: OrcaUiState,
    onSelectCharacter: (Int) -> Unit,
    onUpdateCharacter: (CharacterProfile) -> Unit,
    onCreateCharacter: (String) -> Unit,
    onDeleteCharacter: () -> Unit,
) {
    val c = state.activeCharacter ?: return
    var name by remember(c) { mutableStateOf(c.name) }
    var subtitle by remember(c) { mutableStateOf(c.subtitle) }
    var userName by remember(c) { mutableStateOf(c.userName) }
    var rel by remember(c) { mutableStateOf(c.relationshipStage) }
    var mood by remember(c) { mutableStateOf(c.currentMood) }
    var scenario by remember(c) { mutableStateOf(c.currentScenario) }
    var persona by remember(c) { mutableStateOf(c.persona) }
    var speechStyle by remember(c) { mutableStateOf(c.speechStyle) }
    var ngRules by remember(c) { mutableStateOf(c.ngRules) }
    var authorNote by remember(c) { mutableStateOf(c.authorNote) }
    var seeds by remember(c) { mutableStateOf(c.topicSeeds.joinToString("\n")) }
    var isFav by remember(c) { mutableStateOf(c.isFavorite) }
    var isMuted by remember(c) { mutableStateOf(c.isMuted) }
    var proOn by remember(c) { mutableStateOf(c.proactiveEnabled) }
    var newCharName by remember { mutableStateOf("") }

    SectionCard("編集するキャラクターを選択") {
        CharacterSelectorStrip(state.characters, c.id, onSelectCharacter)
    }

    SectionCard("キャラクター設定（${c.name}）") {
        OutlinedTextField(value = name, onValueChange = { name = it }, label = { Text("キャラクター名") }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = subtitle, onValueChange = { subtitle = it }, label = { Text("ひとこと") }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = userName, onValueChange = { userName = it }, label = { Text("ユーザーへの呼び名") }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = rel, onValueChange = { rel = it }, label = { Text("関係性ステージ") }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = mood, onValueChange = { mood = it }, label = { Text("現在の気分") }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = scenario, onValueChange = { scenario = it }, label = { Text("現在のシチュエーション") }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = persona, onValueChange = { persona = it }, label = { Text("人格・背景プロンプト") }, minLines = 3, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = speechStyle, onValueChange = { speechStyle = it }, label = { Text("口調・話し方ルール") }, minLines = 3, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = ngRules, onValueChange = { ngRules = it }, label = { Text("厳守事項・NGルール") }, minLines = 3, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = authorNote, onValueChange = { authorNote = it }, label = { Text("直前リマインダー") }, minLines = 2, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = seeds, onValueChange = { seeds = it }, label = { Text("自発話題シード（1行1つ）") }, minLines = 3, modifier = Modifier.fillMaxWidth())

        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
            Text("お気に入り (★)", fontSize = 13.sp, color = OrcaTextPrimary)
            Switch(checked = isFav, onCheckedChange = { isFav = it })
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
            Text("通知ミュート (🔇)", fontSize = 13.sp, color = OrcaTextPrimary)
            Switch(checked = isMuted, onCheckedChange = { isMuted = it })
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
            Text("自発メッセージ参加", fontSize = 13.sp, color = OrcaTextPrimary)
            Switch(checked = proOn, onCheckedChange = { proOn = it })
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(
                onClick = {
                    onUpdateCharacter(
                        c.copy(
                            name = name.trim(),
                            subtitle = subtitle.trim(),
                            userName = userName.trim(),
                            relationshipStage = rel.trim(),
                            currentMood = mood.trim(),
                            currentScenario = scenario.trim(),
                            persona = persona.trim(),
                            speechStyle = speechStyle.trim(),
                            ngRules = ngRules.trim(),
                            authorNote = authorNote.trim(),
                            topicSeeds = seeds.lines().map { it.trim() }.filter { it.isNotEmpty() },
                            isFavorite = isFav,
                            isMuted = isMuted,
                            proactiveEnabled = proOn,
                        )
                    )
                },
                colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
            ) { Text("キャラ設定を保存", color = Color.White) }

            OutlinedButton(onClick = onDeleteCharacter) { Text("削除") }
        }
    }

    SectionCard("新規キャラクター追加") {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(value = newCharName, onValueChange = { newCharName = it }, label = { Text("新しいキャラ名") }, modifier = Modifier.weight(1f))
            Button(
                colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
                onClick = {
                    if (newCharName.isNotBlank()) {
                        onCreateCharacter(newCharName)
                        newCharName = ""
                    }
                },
            ) { Text("作成", color = Color.White) }
        }
    }
}

@Composable
private fun RagTab(
    state: OrcaUiState,
    onSelectCharacter: (Int) -> Unit,
    onUpdateSettings: (JSONObject) -> Unit,
    onSaveLore: (LoreEntry) -> Unit,
    onDeleteLore: (Int) -> Unit,
    onSearchLore: (String, (List<RagHit>) -> Unit) -> Unit,
) {
    val s = state.settings
    var ragEnabled by remember(s) { mutableStateOf(s.ragEnabled) }
    var topK by remember(s) { mutableStateOf(s.ragTopK.toString()) }
    var useEmb by remember(s) { mutableStateOf(s.ragUseEmbeddings) }

    var searchQuery by remember { mutableStateOf("") }
    var searchHits by remember { mutableStateOf<List<RagHit>>(emptyList()) }

    var editId by remember { mutableIntStateOf(0) }
    var title by remember { mutableStateOf("") }
    var category by remember { mutableStateOf("背景設定") }
    var keywords by remember { mutableStateOf("") }
    var priority by remember { mutableStateOf("5") }
    var always by remember { mutableStateOf(false) }
    var content by remember { mutableStateOf("") }

    SectionCard("対象キャラクター (${state.activeCharacter?.name ?: ""})") {
        CharacterSelectorStrip(state.characters, state.activeCharacter?.id, onSelectCharacter)
    }

    SectionCard("RAG設定") {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
            Text("RAG有効", fontSize = 13.sp, color = OrcaTextPrimary)
            Switch(checked = ragEnabled, onCheckedChange = { ragEnabled = it })
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
            Text("Embeddings併用 (--embedding)", fontSize = 13.sp, color = OrcaTextPrimary)
            Switch(checked = useEmb, onCheckedChange = { useEmb = it })
        }
        OutlinedTextField(value = topK, onValueChange = { topK = it }, label = { Text("Top-K") }, modifier = Modifier.fillMaxWidth())
        Button(
            onClick = {
                onUpdateSettings(JSONObject().apply {
                    put("rag_enabled", ragEnabled)
                    put("rag_top_k", topK.toIntOrNull() ?: 3)
                    put("rag_use_embeddings", useEmb)
                })
            },
            colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
        ) { Text("RAG設定を保存", color = Color.White) }
    }

    SectionCard("RAG検索テスト") {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(value = searchQuery, onValueChange = { searchQuery = it }, label = { Text("検索クエリ") }, modifier = Modifier.weight(1f))
            Button(
                colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
                onClick = { onSearchLore(searchQuery) { searchHits = it } },
            ) { Text("検索", color = Color.White) }
        }
        searchHits.forEach { hit ->
            Text("・[${hit.score}] ${hit.title} (${hit.reason})", fontSize = 12.sp, fontWeight = FontWeight.Bold, color = OrcaAccent)
            Text(hit.content, fontSize = 11.sp, color = OrcaTextSecondary)
        }
    }

    SectionCard(if (editId == 0) "背景知識を追加" else "背景知識を編集") {
        OutlinedTextField(value = title, onValueChange = { title = it }, label = { Text("タイトル") }, modifier = Modifier.fillMaxWidth())
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(value = category, onValueChange = { category = it }, label = { Text("カテゴリ") }, modifier = Modifier.weight(1f))
            OutlinedTextField(value = priority, onValueChange = { priority = it }, label = { Text("優先度(1-10)") }, modifier = Modifier.weight(1f))
        }
        OutlinedTextField(value = keywords, onValueChange = { keywords = it }, label = { Text("キーワード(カンマ区切り)") }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = content, onValueChange = { content = it }, label = { Text("内容") }, minLines = 3, modifier = Modifier.fillMaxWidth())
        Row(verticalAlignment = Alignment.CenterVertically) {
            Checkbox(checked = always, onCheckedChange = { always = it })
            Text("常時プロンプトに含める", fontSize = 12.sp, color = OrcaTextPrimary)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(
                onClick = {
                    val cid = state.activeCharacter?.id ?: return@Button
                    if (title.isBlank() || content.isBlank()) return@Button
                    onSaveLore(
                        LoreEntry(
                            id = editId,
                            characterId = cid,
                            title = title.trim(),
                            category = category.trim(),
                            keywords = keywords.trim(),
                            content = content.trim(),
                            priority = priority.toIntOrNull()?.coerceIn(1, 10) ?: 5,
                            alwaysInclude = always,
                            enabled = true,
                        )
                    )
                    editId = 0; title = ""; keywords = ""; content = ""; always = false
                },
                colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
            ) { Text(if (editId == 0) "追加" else "更新", color = Color.White) }
            if (editId != 0) {
                OutlinedButton(onClick = {
                    editId = 0; title = ""; keywords = ""; content = ""; always = false
                }) { Text("キャンセル") }
            }
        }
    }

    SectionCard("登録済み背景知識 (${state.lore.size}件)") {
        state.lore.forEach { item ->
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(OrcaSurfaceElevated, RoundedCornerShape(10.dp))
                    .padding(10.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(item.title, fontWeight = FontWeight.Bold, fontSize = 13.sp, color = OrcaTextPrimary, modifier = Modifier.weight(1f))
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        OutlinedButton(onClick = {
                            editId = item.id
                            title = item.title
                            category = item.category
                            keywords = item.keywords
                            priority = item.priority.toString()
                            always = item.alwaysInclude
                            content = item.content
                        }) { Text("編集", fontSize = 11.sp) }
                        OutlinedButton(onClick = { onDeleteLore(item.id) }) { Text("削除", fontSize = 11.sp) }
                    }
                }
                Text(item.content, fontSize = 12.sp, color = OrcaTextSecondary)
            }
        }
    }
}

@Composable
private fun DebugTab(
    state: OrcaUiState,
    onUpdateSettings: (JSONObject) -> Unit,
    onTriggerProactive: (String, Int?) -> Unit,
    onRefreshLogs: () -> Unit,
    onToggleSound: () -> Unit,
    onToggleNotifications: () -> Unit,
    onToggleBgService: () -> Unit,
    onSendTestNotification: () -> Unit,
    onOpenNotifSettings: () -> Unit,
) {
    val s = state.settings
    var fastMode by remember(s) { mutableStateOf(s.debugFastMode) }
    var timeOverride by remember(s) { mutableStateOf(s.debugTimeOverride) }
    var targetCharId by remember(state.activeCharacter?.id) {
        mutableIntStateOf(state.activeCharacter?.id ?: state.characters.firstOrNull()?.id ?: 1)
    }

    SectionCard("通知・動作設定") {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.weight(1f)) {
                Text("メッセージ通知 (ポップアップ)", fontSize = 13.sp, color = OrcaTextPrimary, fontWeight = FontWeight.Bold)
                Text(
                    if (state.notifPermissionGranted) "OS通知権限：許可済み" else "OS通知権限がオフです（下のボタンで許可）",
                    fontSize = 11.sp,
                    color = if (state.notifPermissionGranted) OrcaAccent else Color(0xFFEF4444),
                )
            }
            Switch(checked = state.notificationsEnabled, onCheckedChange = { onToggleNotifications() })
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.weight(1f)) {
                Text("バックグラウンド常駐受信", fontSize = 13.sp, color = OrcaTextPrimary)
                Text("アプリを閉じていてもPCから着信通知を受信", fontSize = 11.sp, color = OrcaTextSecondary)
            }
            Switch(checked = state.bgServiceEnabled, onCheckedChange = { onToggleBgService() })
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
            Text("着信音 (🔔)", fontSize = 13.sp, color = OrcaTextPrimary)
            Switch(checked = state.soundEnabled, onCheckedChange = { onToggleSound() })
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            Button(
                onClick = onSendTestNotification,
                colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
            ) { Text("🔔 テスト通知を送信", color = Color.White, fontSize = 12.sp) }
            OutlinedButton(onClick = onOpenNotifSettings) {
                Text(if (state.notifPermissionGranted) "OS通知設定" else "通知権限を許可", fontSize = 12.sp)
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
            Text("デバッグ高速化モード（最大3秒）", fontSize = 13.sp, color = OrcaTextPrimary)
            Switch(checked = fastMode, onCheckedChange = { fastMode = it })
        }
        OutlinedTextField(
            value = timeOverride,
            onValueChange = { timeOverride = it },
            label = { Text("時刻オーバーライド (例: Mon 10:00, Sun 02:00)") },
            modifier = Modifier.fillMaxWidth(),
        )
        LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            items(listOf("Mon 10:00" to "平日昼", "Sun 02:00" to "土深夜", "Mon 02:00" to "日深夜", "" to "実時刻")) { (v, lbl) ->
                OutlinedButton(onClick = { timeOverride = v }) { Text(lbl, fontSize = 11.sp) }
            }
        }
        Text("発火対象キャラクター:", color = OrcaTextSecondary, fontSize = 12.sp, fontWeight = FontWeight.Bold)
        CharacterSelectorStrip(state.characters, targetCharId) { targetCharId = it }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(
                onClick = {
                    onUpdateSettings(JSONObject().apply {
                        put("debug_fast_mode", fastMode)
                        put("debug_time_override", timeOverride.trim())
                    })
                },
                colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
            ) { Text("反映", color = Color.White) }
            Button(onClick = { onTriggerProactive("initial", targetCharId) }) { Text("⚡ 自発発火") }
            OutlinedButton(onClick = { onTriggerProactive("followup", targetCharId) }) { Text("💬 追撃") }
        }
    }

    val sched = state.status.schedule
    SectionCard("現在の状態") {
        Text("${sched.dateStr} (${sched.weekdayJa}) ${sched.timeStr} | ${sched.slotLabel} | レベル: ${sched.level}", fontSize = 12.sp, fontWeight = FontWeight.Bold, color = OrcaTextPrimary)
        Text(sched.contextText, fontSize = 12.sp, color = OrcaTextSecondary)
        Text("未返信数: ${state.status.proactiveUnansweredCount} | クールダウン残: ${state.status.cooldownRemainingMinutes}分", fontSize = 12.sp, color = OrcaTextPrimary)
    }

    SectionCard("エンジンログ") {
        OutlinedButton(onClick = onRefreshLogs) { Text("ログ更新") }
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .background(Color(0xFF0A0B0D), RoundedCornerShape(10.dp))
                .padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            state.debugLogs.reversed().take(25).forEach { log ->
                Text(
                    text = "[${log.ts}] ${log.event} ${log.detail}",
                    color = Color(0xFFE2E8F0),
                    fontFamily = FontFamily.Monospace,
                    fontSize = 11.sp,
                )
            }
        }
    }
}
