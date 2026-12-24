package com.orcatalk.app.ui

import android.content.Intent
import android.graphics.BitmapFactory
import android.util.Base64
import android.widget.Toast
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import com.orcatalk.app.data.AttachmentInfo
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.scaleIn
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.orcatalk.app.data.CharacterProfile
import com.orcatalk.app.data.ChatMessage
import com.orcatalk.app.data.LoreEntry
import com.orcatalk.app.ui.theme.CharBubbleColor
import com.orcatalk.app.ui.theme.OrcaBg
import com.orcatalk.app.ui.theme.OrcaBorder
import com.orcatalk.app.ui.theme.OrcaAccent
import com.orcatalk.app.ui.theme.OrcaBadge
import com.orcatalk.app.ui.theme.OrcaSurface
import com.orcatalk.app.ui.theme.OrcaSurfaceElevated
import com.orcatalk.app.ui.theme.OrcaTextMuted
import com.orcatalk.app.ui.theme.OrcaTextPrimary
import com.orcatalk.app.ui.theme.OrcaTextSecondary
import com.orcatalk.app.ui.theme.OrcaAvatarDefault

@Composable
fun CharacterAvatar(
    character: CharacterProfile?,
    size: Dp = 38.dp,
) {
    val bmp = remember(character?.avatarImage) {
        val raw = character?.avatarImage.orEmpty()
        if (raw.isBlank()) null
        else runCatching {
            val b64 = raw.substringAfter(",", raw)
            val bytes = Base64.decode(b64, Base64.DEFAULT)
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
        }.getOrNull()
    }

    val bgColor = remember(character?.avatarColor) {
        runCatching { Color(android.graphics.Color.parseColor(character?.avatarColor ?: "#2391A6")) }
            .getOrElse { OrcaAvatarDefault }
    }

    Box(
        modifier = Modifier
            .size(size)
            .clip(CircleShape)
            .background(bgColor)
            .border(1.dp, OrcaBorder, CircleShape),
        contentAlignment = Alignment.Center,
    ) {
        if (bmp != null) {
            Image(
                bitmap = bmp,
                contentDescription = character?.name,
                modifier = Modifier.fillMaxSize(),
                contentScale = ContentScale.Crop,
            )
        } else {
            val txt = character?.avatarText?.ifBlank { character.name.take(1) } ?: "?"
            Text(
                text = txt,
                color = Color.White,
                fontWeight = FontWeight.ExtraBold,
                fontSize = (size.value * 0.42f).sp,
            )
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ChatScreen(
    state: OrcaUiState,
    wsConnected: Boolean,
    onBack: () -> Unit,
    onRetryLoad: () -> Unit,
    onSendMessage: (String) -> Unit,
    onSaveLore: (LoreEntry) -> Unit,
    onOpenSettings: (Int) -> Unit,
    onStartBoost: (Int, Int?, Double, Boolean) -> Unit,
    onStopBoost: () -> Unit,
    onOpenAttachment: (AttachmentInfo) -> Unit = {},
    onCloseAttachment: () -> Unit = {},
) {
    val listState = rememberLazyListState()
    var inputText by remember { mutableStateOf("") }
    LaunchedEffect(state.failedDraft) {
        // Give unsent text back instead of losing it.
        state.failedDraft?.let { if (inputText.isBlank()) inputText = it }
    }
    var ragTargetMsg by remember { mutableStateOf<ChatMessage?>(null) }
    var showBoostDialog by remember { mutableStateOf(false) }

    LaunchedEffect(state.messages.size, state.isTyping) {
        val total = state.messages.size + if (state.isTyping) 1 else 0
        if (total > 0) {
            listState.animateScrollToItem(total - 1)
        }
    }

    Scaffold(
        modifier = Modifier.fillMaxSize(),
        containerColor = OrcaBg,
        topBar = {
            Column {
                TopAppBar(
                    colors = TopAppBarDefaults.topAppBarColors(
                        containerColor = OrcaSurface,
                        titleContentColor = OrcaTextPrimary,
                    ),
                    navigationIcon = {
                        IconButton(onClick = onBack) {
                            Icon(
                                Icons.AutoMirrored.Filled.ArrowBack,
                                contentDescription = "トーク一覧へ戻る",
                                tint = OrcaTextPrimary,
                            )
                        }
                    },
                    title = {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            CharacterAvatar(state.activeCharacter, size = 36.dp)
                            Spacer(Modifier.width(9.dp))
                            Column(modifier = Modifier.weight(1f, fill = false)) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text(
                                        text = state.activeCharacter?.name ?: "OrcaTalk",
                                        fontWeight = FontWeight.ExtraBold,
                                        fontSize = 15.5.sp,
                                        color = OrcaTextPrimary,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                    Spacer(Modifier.width(6.dp))
                                    Box(
                                        modifier = Modifier
                                            .size(8.dp)
                                            .clip(CircleShape)
                                            .background(if (wsConnected) OrcaAccent else OrcaBadge),
                                    )
                                }
                                Text(
                                    text = when {
                                        state.isTyping && state.typingSenderName.isNotBlank() -> "${state.typingSenderName}が入力中..."
                                        state.isTyping -> "入力中..."
                                        state.activeCharacter?.isGroup == true && state.activeCharacter.memberNames.isNotEmpty() ->
                                            "👥 ${state.activeCharacter.memberNames.joinToString("・")}"
                                        else -> state.activeCharacter?.subtitle?.ifBlank { "オンライン" } ?: ""
                                    },
                                    fontSize = 11.sp,
                                    color = if (state.isTyping) OrcaAccent else OrcaTextSecondary,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                    },
                    actions = {
                        Surface(
                            color = if (state.status.boostActive) Color(0xFFEA580C) else OrcaSurfaceElevated,
                            shape = RoundedCornerShape(999.dp),
                            modifier = Modifier
                                .clickable { showBoostDialog = true }
                                .padding(end = 4.dp),
                        ) {
                            Text(
                                text = "🔥",
                                fontSize = 13.sp,
                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                            )
                        }
                        IconButton(onClick = { onOpenSettings(1) }, modifier = Modifier.size(38.dp)) {
                            Icon(Icons.Default.Settings, contentDescription = "設定", tint = OrcaTextPrimary)
                        }
                    },
                )

                BoostBanner(status = state.status, onStop = onStopBoost)
            }
        },
        bottomBar = {
            Surface(
                color = OrcaSurface,
                modifier = Modifier
                    .fillMaxWidth()
                    .navigationBarsPadding()
                    .imePadding(),
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 10.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.Bottom,
                ) {
                    OutlinedTextField(
                        value = inputText,
                        onValueChange = { inputText = it },
                        placeholder = { Text("メッセージを入力...", color = OrcaTextMuted, fontSize = 14.sp) },
                        maxLines = 4,
                        shape = RoundedCornerShape(22.dp),
                        modifier = Modifier.weight(1f),
                    )
                    Spacer(Modifier.width(8.dp))
                    Button(
                        onClick = {
                            if (inputText.isNotBlank()) {
                                onSendMessage(inputText)
                                inputText = ""
                            }
                        },
                        shape = CircleShape,
                        colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
                        contentPadding = PaddingValues(0.dp),
                        modifier = Modifier.size(46.dp),
                    ) {
                        Icon(Icons.AutoMirrored.Filled.Send, contentDescription = "送信", tint = Color.White)
                    }
                }
            }
        },
    ) { innerPadding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding),
        ) {
            when {
                state.chatLoading && state.messages.isEmpty() -> {
                    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator(color = OrcaAccent, modifier = Modifier.size(32.dp))
                    }
                }

                state.chatError != null && state.messages.isEmpty() -> {
                    Column(
                        modifier = Modifier
                            .fillMaxSize()
                            .padding(24.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.Center,
                    ) {
                        Text(
                            text = state.chatError,
                            color = Color(0xFFFCA5A5),
                            fontSize = 13.sp,
                        )
                        Spacer(Modifier.height(12.dp))
                        Button(
                            onClick = onRetryLoad,
                            colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
                        ) { Text("再読み込み", color = Color.White, fontWeight = FontWeight.Bold) }
                    }
                }

                state.messages.isEmpty() && !state.isTyping -> {
                    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        Text(
                            text = "メッセージを送って会話を始めましょう",
                            color = OrcaTextMuted,
                            fontSize = 13.sp,
                        )
                    }
                }

                else -> {
                    LazyColumn(
                        state = listState,
                        modifier = Modifier
                            .fillMaxSize()
                            .padding(horizontal = 10.dp),
                        contentPadding = PaddingValues(vertical = 12.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        itemsIndexed(state.messages, key = { _, m -> m.id }) { index, msg ->
                            val prev = if (index > 0) state.messages[index - 1] else null
                            val curDate = msg.createdAt.take(10)
                            val prevDate = prev?.createdAt?.take(10).orEmpty()
                            val grouped = prev != null &&
                                msg.role == "assistant" &&
                                prev.role == "assistant" &&
                                prevDate == curDate &&
                                prev.senderCharacterId == msg.senderCharacterId

                            Column(modifier = Modifier.fillMaxWidth()) {
                                if (curDate.isNotBlank() && curDate != prevDate) {
                                    DateDivider(curDate)
                                }
                                MessageBubbleItem(
                                    message = msg,
                                    character = state.activeCharacter,
                                    grouped = grouped,
                                    onSaveToRag = { ragTargetMsg = msg },
                                    onOpenAttachment = onOpenAttachment,
                                )
                            }
                        }

                        if (state.isTyping) {
                            item(key = "typing_indicator") {
                                val typingChar = state.typingSenderId?.let { tid ->
                                    state.characters.find { it.id == tid }
                                } ?: state.activeCharacter
                                TypingIndicatorBubble(typingChar, state.typingSenderName)
                            }
                        }
                    }
                }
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

    state.viewingAttachment?.let { att ->
        val context = LocalContext.current
        val clipboard = LocalClipboardManager.current
        val bodyText = state.viewingAttachmentContent ?: ""
        AlertDialog(
            containerColor = OrcaSurface,
            onDismissRequest = onCloseAttachment,
            title = {
                Column {
                    Text(att.filename, color = OrcaTextPrimary, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                    Text(
                        "${att.sizeBytes} bytes",
                        color = OrcaTextSecondary,
                        fontSize = 11.sp,
                    )
                }
            },
            text = {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(320.dp)
                        .clip(RoundedCornerShape(8.dp))
                        .background(OrcaSurfaceElevated)
                        .padding(10.dp)
                        .verticalScroll(rememberScrollState()),
                ) {
                    when {
                        state.viewingAttachmentLoading -> {
                            CircularProgressIndicator(
                                color = OrcaAccent,
                                modifier = Modifier.align(Alignment.Center),
                            )
                        }
                        state.viewingAttachmentError != null -> {
                            Text(
                                text = "読み込みエラー: ${state.viewingAttachmentError}",
                                color = OrcaBadge,
                                fontSize = 13.sp,
                            )
                        }
                        else -> {
                            SelectionContainer {
                                Text(
                                    text = bodyText,
                                    color = OrcaTextPrimary,
                                    fontSize = 12.5.sp,
                                    fontFamily = FontFamily.Monospace,
                                    lineHeight = 18.sp,
                                )
                            }
                        }
                    }
                }
            },
            confirmButton = {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(
                        enabled = bodyText.isNotEmpty(),
                        onClick = {
                            clipboard.setText(AnnotatedString(bodyText))
                            Toast.makeText(context, "コピーしました", Toast.LENGTH_SHORT).show()
                        },
                    ) { Text("コピー") }
                    TextButton(
                        enabled = bodyText.isNotEmpty(),
                        onClick = {
                            val shareIntent = Intent(Intent.ACTION_SEND).apply {
                                type = "text/plain"
                                putExtra(Intent.EXTRA_SUBJECT, att.filename)
                                putExtra(Intent.EXTRA_TEXT, bodyText)
                            }
                            runCatching {
                                context.startActivity(Intent.createChooser(shareIntent, att.filename))
                            }
                        },
                    ) { Text("共有") }
                    Button(
                        colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
                        onClick = onCloseAttachment,
                    ) { Text("閉じる", color = Color.White) }
                }
            },
        )
    }

    ragTargetMsg?.let { target ->
        var title by remember { mutableStateOf("${state.activeCharacter?.name ?: ""}との会話メモ") }
        var keywords by remember { mutableStateOf("") }
        AlertDialog(
            containerColor = OrcaSurface,
            onDismissRequest = { ragTargetMsg = null },
            title = { Text("背景知識(RAG)に記憶", color = OrcaTextPrimary) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(value = title, onValueChange = { title = it }, label = { Text("タイトル") })
                    OutlinedTextField(value = keywords, onValueChange = { keywords = it }, label = { Text("キーワード(カンマ区切り)") })
                    Text(target.content, fontSize = 12.sp, color = OrcaTextSecondary, maxLines = 4)
                }
            },
            confirmButton = {
                Button(
                    colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
                    onClick = {
                        val cid = state.activeCharacter?.id ?: return@Button
                        onSaveLore(
                            LoreEntry(
                                id = 0,
                                characterId = cid,
                                title = title.trim(),
                                category = "会話の記憶",
                                keywords = keywords.trim(),
                                content = target.content,
                                priority = 6,
                            )
                        )
                        ragTargetMsg = null
                    },
                ) { Text("保存", color = Color.White) }
            },
            dismissButton = {
                TextButton(onClick = { ragTargetMsg = null }) { Text("キャンセル") }
            },
        )
    }
}

@Composable
private fun DateDivider(dateStr: String) {
    Box(modifier = Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
        Surface(
            color = OrcaSurfaceElevated,
            shape = RoundedCornerShape(999.dp),
            modifier = Modifier.padding(vertical = 6.dp),
        ) {
            Text(
                text = dateStr,
                color = OrcaTextSecondary,
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(horizontal = 12.dp, vertical = 3.dp),
            )
        }
    }
}

@Composable
private fun MessageBubbleItem(
    message: ChatMessage,
    character: CharacterProfile?,
    grouped: Boolean,
    onSaveToRag: () -> Unit,
    onOpenAttachment: (AttachmentInfo) -> Unit = {},
) {
    val isUser = message.role == "user"
    val hhmm = if (message.createdAt.length >= 16) message.createdAt.substring(11, 16) else ""

    AnimatedVisibility(
        visible = true,
        enter = fadeIn(tween(180)) + scaleIn(initialScale = 0.94f, animationSpec = tween(180)),
    ) {
        if (isUser) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.End,
                verticalAlignment = Alignment.Bottom,
            ) {
                Column(horizontalAlignment = Alignment.End, modifier = Modifier.padding(end = 6.dp)) {
                    if (message.isRead) {
                        Text("既読", color = OrcaAccent, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                    }
                    Text(hhmm, color = OrcaTextMuted, fontSize = 10.sp)
                }
                Surface(
                    color = OrcaAccent,
                    shape = RoundedCornerShape(18.dp, 18.dp, 4.dp, 18.dp),
                    modifier = Modifier.widthIn(max = 270.dp),
                ) {
                    Text(
                        text = message.content,
                        color = Color(0xFF08141A),
                        fontSize = 14.5.sp,
                        fontWeight = FontWeight.Medium,
                        modifier = Modifier.padding(horizontal = 13.dp, vertical = 9.dp),
                    )
                }
            }
        } else {
            val speakerChar = if (message.senderName.isNotBlank()) {
                CharacterProfile(
                    id = message.senderCharacterId ?: 0,
                    name = message.senderName,
                    avatarText = message.senderAvatarText.ifBlank { message.senderName.take(1) },
                    avatarColor = message.senderAvatarColor.ifBlank { "#2391A6" },
                    avatarImage = message.senderAvatarImage,
                )
            } else {
                character
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.Start,
                verticalAlignment = Alignment.Top,
            ) {
                if (!grouped) {
                    CharacterAvatar(speakerChar, size = 34.dp)
                } else {
                    Spacer(Modifier.width(34.dp))
                }
                Spacer(Modifier.width(8.dp))
                Column {
                    if (!grouped) {
                        Text(
                            text = speakerChar?.name ?: "Character",
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Bold,
                            color = OrcaTextSecondary,
                            modifier = Modifier.padding(start = 2.dp, bottom = 3.dp),
                        )
                    }
                    Row(verticalAlignment = Alignment.Bottom) {
                        val att = message.attachment
                        if (att != null) {
                            val extLabel = att.ext.removePrefix(".").uppercase().ifBlank { "FILE" }
                            val badgeColor = when (extLabel) {
                                "MD" -> Color(0xFF4A90E2)
                                "TXT" -> Color(0xFF10B981)
                                "CSV" -> Color(0xFFF59E0B)
                                else -> Color(0xFF8B5CF6)
                            }
                            Surface(
                                color = CharBubbleColor,
                                shape = RoundedCornerShape(
                                    topStart = if (grouped) 18.dp else 4.dp,
                                    topEnd = 18.dp,
                                    bottomEnd = 18.dp,
                                    bottomStart = 18.dp,
                                ),
                                modifier = Modifier
                                    .widthIn(min = 210.dp, max = 275.dp)
                                    .clickable { onOpenAttachment(att) },
                            ) {
                                Column(
                                    modifier = Modifier.padding(12.dp),
                                    verticalArrangement = Arrangement.spacedBy(6.dp),
                                ) {
                                    Row(
                                        verticalAlignment = Alignment.CenterVertically,
                                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                                    ) {
                                        Surface(color = badgeColor, shape = RoundedCornerShape(6.dp)) {
                                            Text(
                                                text = extLabel,
                                                color = Color.White,
                                                fontSize = 10.sp,
                                                fontWeight = FontWeight.ExtraBold,
                                                modifier = Modifier.padding(horizontal = 7.dp, vertical = 3.dp),
                                            )
                                        }
                                        Column(modifier = Modifier.weight(1f)) {
                                            Text(
                                                text = att.filename,
                                                color = OrcaTextPrimary,
                                                fontSize = 13.5.sp,
                                                fontWeight = FontWeight.Bold,
                                                maxLines = 1,
                                                overflow = TextOverflow.Ellipsis,
                                            )
                                            val sizeLabel = if (att.sizeBytes < 1024) {
                                                "${att.sizeBytes} B"
                                            } else {
                                                String.format("%.1f KB", att.sizeBytes / 1024.0)
                                            }
                                            Text(
                                                text = sizeLabel,
                                                color = OrcaTextSecondary,
                                                fontSize = 10.5.sp,
                                            )
                                        }
                                    }
                                    if (att.summary.isNotBlank()) {
                                        Text(
                                            text = att.summary,
                                            color = OrcaTextSecondary,
                                            fontSize = 12.sp,
                                            maxLines = 2,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                    }
                                    Text(
                                        text = "📄 タップして開く",
                                        color = OrcaAccent,
                                        fontSize = 11.5.sp,
                                        fontWeight = FontWeight.Bold,
                                    )
                                }
                            }
                        } else {
                            Surface(
                                color = CharBubbleColor,
                                shape = RoundedCornerShape(
                                    topStart = if (grouped) 18.dp else 4.dp,
                                    topEnd = 18.dp,
                                    bottomEnd = 18.dp,
                                    bottomStart = 18.dp,
                                ),
                                modifier = Modifier
                                    .widthIn(max = 265.dp)
                                    .clickable { onSaveToRag() },
                            ) {
                                Text(
                                    text = message.content,
                                    color = OrcaTextPrimary,
                                    fontSize = 14.5.sp,
                                    modifier = Modifier.padding(horizontal = 13.dp, vertical = 9.dp),
                                )
                            }
                        }
                        Spacer(Modifier.width(6.dp))
                        Text(hhmm, color = OrcaTextMuted, fontSize = 10.sp)
                    }
                }
            }
        }
    }
}

@Composable
private fun TypingIndicatorBubble(character: CharacterProfile?, senderName: String = "") {
    val transition = rememberInfiniteTransition(label = "typing")
    val phase by transition.animateFloat(
        initialValue = 0f,
        targetValue = 3f,
        animationSpec = infiniteRepeatable(
            animation = tween(900),
            repeatMode = RepeatMode.Restart,
        ),
        label = "dots",
    )

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(top = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        CharacterAvatar(character, size = 34.dp)
        Spacer(Modifier.width(8.dp))
        Surface(
            color = CharBubbleColor,
            shape = RoundedCornerShape(4.dp, 18.dp, 18.dp, 18.dp),
        ) {
            Row(
                modifier = Modifier.padding(horizontal = 13.dp, vertical = 9.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp),
            ) {
                Text(
                    text = if (senderName.isNotBlank()) "${senderName}が入力中" else "入力中",
                    color = OrcaTextSecondary,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold,
                )
                for (i in 0..2) {
                    val active = phase.toInt() % 3 == i
                    Box(
                        modifier = Modifier
                            .size(6.dp)
                            .clip(CircleShape)
                            .background(if (active) OrcaAccent else OrcaAccent.copy(alpha = 0.3f)),
                    )
                }
            }
        }
    }
}
