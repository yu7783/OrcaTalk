package com.momotalk.app.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import com.momotalk.app.data.CharacterProfile
import com.momotalk.app.data.DiscoveredPc
import com.momotalk.app.ui.theme.LineBg
import com.momotalk.app.ui.theme.LineBorder
import com.momotalk.app.ui.theme.LineGreen
import com.momotalk.app.ui.theme.LineRedBadge
import com.momotalk.app.ui.theme.LineSurface
import com.momotalk.app.ui.theme.LineSurfaceElevated
import com.momotalk.app.ui.theme.LineTextMuted
import com.momotalk.app.ui.theme.LineTextPrimary
import com.momotalk.app.ui.theme.LineTextSecondary
import java.time.LocalDate

@Composable
fun TalkListScreen(
    state: MomoUiState,
    wsConnected: Boolean,
    onOpenChat: (Int) -> Unit,
    onCreateCharacter: (String, String, String) -> Unit,
    onCreateGroup: (String, String, List<Int>) -> Unit,
    onImportPreset: (Int) -> Unit,
    onToggleFlag: (Int, String, Boolean) -> Unit,
    onEditCharacter: (Int) -> Unit,
    onClearHistory: (Int) -> Unit,
    onDeleteCharacter: (Int) -> Unit,
    onStartBoost: (Int, Int?, Double, Boolean) -> Unit,
    onStopBoost: () -> Unit,
    onRefresh: () -> Unit,
    onScanLan: () -> Unit,
    onQuickPair: (DiscoveredPc) -> Unit,
    onPairQr: (String) -> Unit,
    onPairManualCode: (String, String) -> Unit,
    onSaveEndpoints: (String, String) -> Unit,
    onClearPairing: () -> Unit,
    onTestSwitchEndpoint: () -> Unit = {},
) {
    var searchQuery by remember { mutableStateOf("") }
    var showAddDialog by remember { mutableStateOf(false) }
    var showConnectDialog by remember { mutableStateOf(false) }
    var showBoostDialog by remember { mutableStateOf(false) }
    var actionTarget by remember { mutableStateOf<CharacterProfile?>(null) }

    val qrLauncher = rememberLauncherForActivityResult(ScanContract()) { result ->
        val raw = result.contents
        if (!raw.isNullOrBlank()) {
            onPairQr(raw)
        }
    }

    val filteredChars = remember(state.characters, searchQuery) {
        val q = searchQuery.trim().lowercase()
        state.characters.filter { c ->
            q.isEmpty() ||
                c.name.lowercase().contains(q) ||
                c.subtitle.lowercase().contains(q) ||
                c.lastMessageText.lowercase().contains(q)
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(LineBg)
            .statusBarsPadding(),
    ) {
        // Clean LINE-dark Header: トーク       🔥 🔌 +
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = "トーク",
                color = LineTextPrimary,
                fontWeight = FontWeight.ExtraBold,
                fontSize = 20.sp,
            )

            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(
                    modifier = Modifier
                        .clip(CircleShape)
                        .clickable { showBoostDialog = true }
                        .padding(8.dp),
                ) {
                    Text("🔥", fontSize = 16.sp)
                    if (state.status.boostActive) {
                        Box(
                            modifier = Modifier
                                .size(7.dp)
                                .clip(CircleShape)
                                .background(Color(0xFFFB923C))
                                .align(Alignment.TopEnd),
                        )
                    }
                }

                Box(
                    modifier = Modifier
                        .clip(CircleShape)
                        .clickable { showConnectDialog = true }
                        .padding(8.dp),
                ) {
                    Text(if (state.isPaired) "🔒" else "🔌", fontSize = 15.sp)
                    Box(
                        modifier = Modifier
                            .size(7.dp)
                            .clip(CircleShape)
                            .background(if (wsConnected) LineGreen else LineRedBadge)
                            .align(Alignment.TopEnd),
                    )
                }

                IconButton(onClick = { showAddDialog = true }) {
                    Icon(
                        Icons.Default.Add,
                        contentDescription = "キャラ追加",
                        tint = LineTextPrimary,
                    )
                }
            }
        }

        // Rounded Dark Search Bar
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp)
                .height(40.dp)
                .clip(RoundedCornerShape(20.dp))
                .background(LineSurfaceElevated)
                .padding(horizontal = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                Icons.Default.Search,
                contentDescription = null,
                tint = LineTextMuted,
                modifier = Modifier.size(18.dp),
            )
            Spacer(Modifier.width(8.dp))
            Box(modifier = Modifier.weight(1f)) {
                if (searchQuery.isEmpty()) {
                    Text("検索", color = LineTextMuted, fontSize = 14.sp)
                }
                BasicTextField(
                    value = searchQuery,
                    onValueChange = { searchQuery = it },
                    singleLine = true,
                    textStyle = TextStyle(color = LineTextPrimary, fontSize = 14.sp),
                    cursorBrush = SolidColor(LineGreen),
                    modifier = Modifier.fillMaxWidth(),
                )
            }
            if (searchQuery.isNotEmpty()) {
                Icon(
                    Icons.Default.Close,
                    contentDescription = "クリア",
                    tint = LineTextSecondary,
                    modifier = Modifier
                        .size(18.dp)
                        .clickable { searchQuery = "" },
                )
            }
        }

        // 1-Tap Pairing & Auto-Discovery Onboarding Card when disconnected or empty
        if (state.connectionError != null || state.characters.isEmpty()) {
            Surface(
                color = LineSurface,
                shape = RoundedCornerShape(14.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 10.dp)
                    .border(1.dp, LineBorder, RoundedCornerShape(14.dp)),
            ) {
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = state.connectionError ?: "PCと接続して会話を始めましょう",
                        color = LineTextPrimary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                    )

                    if (state.discoveredPcs.isNotEmpty()) {
                        state.discoveredPcs.forEach { pc ->
                            Button(
                                colors = ButtonDefaults.buttonColors(containerColor = LineGreen),
                                modifier = Modifier.fillMaxWidth(),
                                onClick = { onQuickPair(pc) },
                            ) {
                                Text(
                                    text = if (pc.pairingOpen) "⚡ ${pc.pcName} にワンタップ接続"
                                    else "⚡ ${pc.pcName} に接続（PCで接続画面を開いてください）",
                                    color = Color.White,
                                    fontWeight = FontWeight.ExtraBold,
                                    fontSize = 12.5.sp,
                                )
                            }
                        }
                    } else {
                        Text(
                            text = if (state.isDiscovering) "🔍 同じWi-Fi内のPCを探しています..."
                            else "PCのOrcaTalk画面で「📱 スマホと簡単接続」を開いてください。",
                            color = LineTextSecondary,
                            fontSize = 11.5.sp,
                        )
                    }

                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedButton(
                            onClick = {
                                onRefresh()
                                onScanLan()
                            },
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(if (state.isDiscovering || state.loading) "更新中..." else "🔄 再読み込み", color = LineTextPrimary, fontSize = 12.sp)
                        }
                        Button(
                            colors = ButtonDefaults.buttonColors(containerColor = LineSurfaceElevated),
                            onClick = {
                                val opts = ScanOptions().apply {
                                    setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                                    setPrompt("PC画面のQRコードをスキャン")
                                    setBeepEnabled(true)
                                    setOrientationLocked(false)
                                }
                                qrLauncher.launch(opts)
                            },
                            modifier = Modifier.weight(1f),
                        ) {
                            Text("📷 QR接続", color = LineGreen, fontWeight = FontWeight.Bold, fontSize = 12.sp)
                        }
                    }
                    TextButton(
                        onClick = { showConnectDialog = true },
                        modifier = Modifier.align(Alignment.End),
                    ) {
                        Text("詳細・コード入力", color = LineTextSecondary, fontSize = 11.sp)
                    }
                }
            }
        }

        Spacer(Modifier.height(6.dp))
        BoostBanner(status = state.status, onStop = onStopBoost)
        Spacer(Modifier.height(4.dp))

        // Character Talk Rows
        LazyColumn(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f),
            contentPadding = PaddingValues(bottom = 16.dp),
        ) {
            items(filteredChars, key = { it.id }) { character ->
                TalkCharacterRow(
                    character = character,
                    onClick = { onOpenChat(character.id) },
                    onLongClick = { actionTarget = character },
                )
            }
        }
    }

    if (showBoostDialog) {
        BoostConfigDialog(
            state = state,
            defaultCharacterId = null,
            onDismiss = { showBoostDialog = false },
            onStart = onStartBoost,
            onStop = onStopBoost,
        )
    }

    // Add Character / Preset / Group Dialog
    if (showAddDialog) {
        var isGroupMode by remember { mutableStateOf(false) }
        var newName by remember { mutableStateOf("") }
        var newSub by remember { mutableStateOf("") }
        var newPersona by remember { mutableStateOf("") }
        val soloChars = remember(state.characters) { state.characters.filter { !it.isGroup } }
        var selectedMemberIds by remember { mutableStateOf(setOf<Int>()) }

        AlertDialog(
            containerColor = LineSurface,
            onDismissRequest = { showAddDialog = false },
            title = {
                Text(
                    if (isGroupMode) "グループチャットを作成" else "新しいキャラクターを追加",
                    color = LineTextPrimary,
                    fontWeight = FontWeight.Bold,
                )
            },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedButton(
                            onClick = { isGroupMode = false },
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(
                                "👤 キャラ",
                                color = if (!isGroupMode) LineGreen else LineTextSecondary,
                                fontWeight = FontWeight.Bold,
                            )
                        }
                        OutlinedButton(
                            onClick = { isGroupMode = true },
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(
                                "👥 グループ",
                                color = if (isGroupMode) LineGreen else LineTextSecondary,
                                fontWeight = FontWeight.Bold,
                            )
                        }
                    }

                    if (!isGroupMode) {
                        if (state.presets.isNotEmpty()) {
                            Text("プリセットを追加", color = LineTextSecondary, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                            LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                items(state.presets) { preset ->
                                    OutlinedButton(onClick = {
                                        onImportPreset(preset.index)
                                        showAddDialog = false
                                    }) {
                                        Text("＋ ${preset.name}", color = LineGreen, fontSize = 12.sp)
                                    }
                                }
                            }
                            HorizontalDivider(color = LineBorder)
                        }
                        OutlinedTextField(
                            value = newName,
                            onValueChange = { newName = it },
                            label = { Text("カスタムキャラ名") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = newSub,
                            onValueChange = { newSub = it },
                            label = { Text("ステータスメッセージ") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = newPersona,
                            onValueChange = { newPersona = it },
                            label = { Text("性格・口調（任意）") },
                            minLines = 2,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    } else {
                        OutlinedTextField(
                            value = newName,
                            onValueChange = { newName = it },
                            label = { Text("グループ名") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = newSub,
                            onValueChange = { newSub = it },
                            label = { Text("ひとこと（任意）") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        Text(
                            "参加メンバー（2人以上選択: ${selectedMemberIds.size}人）",
                            color = LineTextSecondary,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        LazyColumn(modifier = Modifier.height(170.dp)) {
                            items(soloChars, key = { it.id }) { member ->
                                val checked = member.id in selectedMemberIds
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .clickable {
                                            selectedMemberIds = if (checked) {
                                                selectedMemberIds - member.id
                                            } else {
                                                selectedMemberIds + member.id
                                            }
                                        }
                                        .padding(vertical = 6.dp, horizontal = 4.dp),
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Text(
                                        text = if (checked) "☑️ ${member.name}" else "⬜ ${member.name}",
                                        color = if (checked) LineGreen else LineTextPrimary,
                                        fontSize = 13.5.sp,
                                        fontWeight = if (checked) FontWeight.Bold else FontWeight.Normal,
                                    )
                                }
                            }
                        }
                    }
                }
            },
            confirmButton = {
                Button(
                    colors = ButtonDefaults.buttonColors(containerColor = LineGreen),
                    onClick = {
                        if (isGroupMode) {
                            if (newName.isNotBlank() && selectedMemberIds.size >= 2) {
                                onCreateGroup(newName, newSub, selectedMemberIds.toList())
                                showAddDialog = false
                            }
                        } else if (newName.isNotBlank()) {
                            onCreateCharacter(newName, newSub, newPersona)
                            showAddDialog = false
                        }
                    },
                ) { Text("作成", color = Color.White) }
            },
            dismissButton = {
                TextButton(onClick = { showAddDialog = false }) { Text("閉じる") }
            },
        )
    }

    // PC Server Pairing & Connection Dialog
    if (showConnectDialog) {
        PairingAndConnectionDialog(
            state = state,
            onDismiss = { showConnectDialog = false },
            onScanLan = onScanLan,
            onQuickPair = onQuickPair,
            onPairQr = onPairQr,
            onPairManualCode = onPairManualCode,
            onSaveEndpoints = onSaveEndpoints,
            onClearPairing = onClearPairing,
            onTestSwitchEndpoint = onTestSwitchEndpoint,
        )
    }

    // Character Long-press Action Dialog (decluttered)
    actionTarget?.let { target ->
        AlertDialog(
            containerColor = LineSurface,
            onDismissRequest = { actionTarget = null },
            title = { Text(target.name, color = LineTextPrimary, fontWeight = FontWeight.ExtraBold) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    ActionSheetRow(
                        label = if (target.isFavorite) "★ お気に入りから外す" else "☆ お気に入りに追加",
                        onClick = {
                            onToggleFlag(target.id, "is_favorite", !target.isFavorite)
                            actionTarget = null
                        },
                    )
                    ActionSheetRow(
                        label = if (target.isMuted) "🔔 通知ミュートを解除" else "🔇 通知をミュート",
                        onClick = {
                            onToggleFlag(target.id, "is_muted", !target.isMuted)
                            actionTarget = null
                        },
                    )
                    ActionSheetRow(
                        label = if (target.proactiveEnabled) "⏸️ 自発メッセージをOFF" else "▶️ 自発メッセージをON",
                        onClick = {
                            onToggleFlag(target.id, "proactive_enabled", !target.proactiveEnabled)
                            actionTarget = null
                        },
                    )
                    ActionSheetRow(
                        label = "✏️ キャラ設定・RAGを編集",
                        onClick = {
                            onEditCharacter(target.id)
                            actionTarget = null
                        },
                    )
                    ActionSheetRow(
                        label = "🧹 トーク履歴をリセット",
                        textColor = Color(0xFFF59E0B),
                        onClick = {
                            onClearHistory(target.id)
                            actionTarget = null
                        },
                    )
                    ActionSheetRow(
                        label = "🗑️ キャラクターを削除",
                        textColor = LineRedBadge,
                        onClick = {
                            onDeleteCharacter(target.id)
                            actionTarget = null
                        },
                    )
                }
            },
            confirmButton = {
                TextButton(onClick = { actionTarget = null }) { Text("閉じる") }
            },
        )
    }
}

@Composable
private fun ActionSheetRow(
    label: String,
    textColor: Color = LineTextPrimary,
    onClick: () -> Unit,
) {
    Surface(
        color = LineSurfaceElevated,
        shape = RoundedCornerShape(10.dp),
        modifier = Modifier
            .fillMaxWidth()
            .clickable { onClick() },
    ) {
        Text(
            text = label,
            color = textColor,
            fontSize = 14.sp,
            fontWeight = FontWeight.SemiBold,
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 11.dp),
        )
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun TalkCharacterRow(
    character: CharacterProfile,
    onClick: () -> Unit,
    onLongClick: () -> Unit,
) {
    val preview = when {
        character.isTyping -> "入力中..."
        character.lastMessageText.isNotBlank() -> {
            val base = if (character.lastMessageSenderName.isNotBlank()) {
                "${character.lastMessageSenderName}: ${character.lastMessageText}"
            } else {
                character.lastMessageText
            }
            base.replace("\n", " ")
        }
        else -> character.subtitle.ifBlank { "タップしてトークを始める" }
    }
    val timeLabel = remember(character.lastMessageTime) {
        formatLineTimestamp(character.lastMessageTime)
    }

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .combinedClickable(
                onClick = onClick,
                onLongClick = onLongClick,
            )
            .padding(horizontal = 16.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box {
            CharacterAvatar(character, size = 52.dp)
            if (character.isTyping) {
                Box(
                    modifier = Modifier
                        .size(13.dp)
                        .clip(CircleShape)
                        .background(LineGreen)
                        .border(2.dp, LineBg, CircleShape)
                        .align(Alignment.BottomEnd),
                )
            }
        }

        Spacer(Modifier.width(12.dp))

        Column(modifier = Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = character.name,
                    color = LineTextPrimary,
                    fontSize = 15.5.sp,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f, fill = false),
                )
                if (character.isGroup) {
                    Spacer(Modifier.width(5.dp))
                    Text("👥${character.memberIds.size}", color = Color(0xFF818CF8), fontSize = 11.sp, fontWeight = FontWeight.Bold)
                }
                if (character.isFavorite) {
                    Spacer(Modifier.width(4.dp))
                    Text("★", color = Color(0xFFFBBF24), fontSize = 12.sp)
                }
                if (character.isMuted) {
                    Spacer(Modifier.width(4.dp))
                    Text("🔇", fontSize = 11.sp)
                }
            }
            Spacer(Modifier.height(2.dp))
            Text(
                text = preview,
                color = if (character.isTyping) LineGreen else LineTextSecondary,
                fontSize = 13.sp,
                fontWeight = if (character.isTyping) FontWeight.Bold else FontWeight.Normal,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                lineHeight = 17.sp,
            )
        }

        Spacer(Modifier.width(10.dp))

        Column(
            horizontalAlignment = Alignment.End,
            verticalArrangement = Arrangement.Center,
        ) {
            if (timeLabel.isNotBlank()) {
                Text(
                    text = timeLabel,
                    color = LineTextMuted,
                    fontSize = 11.sp,
                )
            }
            if (character.unreadCount > 0) {
                Spacer(Modifier.height(5.dp))
                Box(
                    modifier = Modifier
                        .widthIn(min = 22.dp)
                        .clip(RoundedCornerShape(999.dp))
                        .background(LineGreen)
                        .padding(horizontal = 7.dp, vertical = 2.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        text = if (character.unreadCount > 99) "99+" else character.unreadCount.toString(),
                        color = Color.White,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.ExtraBold,
                    )
                }
            }
        }
    }
}

private fun formatLineTimestamp(iso: String): String {
    if (iso.length < 16) return ""
    val today = runCatching { LocalDate.now().toString() }.getOrDefault("")
    val msgDate = iso.substring(0, 10)
    return if (msgDate == today) {
        iso.substring(11, 16)
    } else {
        val month = msgDate.substring(5, 7).trimStart('0').ifEmpty { "0" }
        val day = msgDate.substring(8, 10).trimStart('0').ifEmpty { "0" }
        "$month/$day"
    }
}
