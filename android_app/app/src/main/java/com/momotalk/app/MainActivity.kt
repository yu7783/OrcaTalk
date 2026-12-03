package com.momotalk.app

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import com.momotalk.app.notify.NotificationHelper
import com.momotalk.app.notify.NotificationState
import com.momotalk.app.ui.ChatScreen
import com.momotalk.app.ui.MomoViewModel
import com.momotalk.app.ui.SettingsScreen
import com.momotalk.app.ui.TalkListScreen
import com.momotalk.app.ui.theme.LineBorder
import com.momotalk.app.ui.theme.LineRedBadge
import com.momotalk.app.ui.theme.LineTextMuted
import com.momotalk.app.ui.theme.LineTextPrimary
import com.momotalk.app.ui.theme.MomoTalkTheme

private enum class HomeTab(val label: String) {
    TALK("トーク"),
    SETTINGS("設定"),
}

class MainActivity : ComponentActivity() {
    private val viewModel: MomoViewModel by viewModels()

    private val requestNotifPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        viewModel.refreshNotifPermission()
        if (granted) {
            viewModel.syncBackgroundService()
            viewModel.showToast("🔔 通知権限を許可しました")
        }
    }

    override fun onStart() {
        super.onStart()
        viewModel.isAppInForeground = true
        viewModel.onAppResumed()
    }

    override fun onStop() {
        viewModel.isAppInForeground = false
        super.onStop()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncomingIntent(intent)
    }

    private fun handleIncomingIntent(intent: Intent?) {
        val raw = intent?.data?.toString()
        if (!raw.isNullOrBlank() && raw.startsWith("momotalk://pair", ignoreCase = true)) {
            viewModel.pairWithQrPayload(raw)
        }
        val cid = intent?.getIntExtra(NotificationHelper.EXTRA_CHARACTER_ID, -1) ?: -1
        if (cid > 0) {
            intent?.removeExtra(NotificationHelper.EXTRA_CHARACTER_ID)
            viewModel.openCharacterChat(cid)
        }
    }

    private fun requestNotificationPermissionOrOpenSettings() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                requestNotifPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
                return
            }
        }
        openSystemNotificationSettings()
    }

    private fun openSystemNotificationSettings() {
        val intent = Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).apply {
            putExtra(Settings.EXTRA_APP_PACKAGE, packageName)
        }
        runCatching { startActivity(intent) }.onFailure {
            val fallback = Intent(
                Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.fromParts("package", packageName, null),
            )
            runCatching { startActivity(fallback) }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handleIncomingIntent(intent)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                requestNotifPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }

        setContent {
            MomoTalkTheme {
                val state by viewModel.uiState.collectAsState()
                val wsConnected by viewModel.wsConnected.collectAsState()
                var currentHomeTab by remember { mutableStateOf(HomeTab.TALK) }
                var chatSettingsOpen by remember { mutableStateOf(false) }
                var settingsTabIdx by remember { mutableIntStateOf(0) }

                LaunchedEffect(state.toastMessage) {
                    val msg = state.toastMessage
                    if (!msg.isNullOrBlank()) {
                        Toast.makeText(this@MainActivity, msg, Toast.LENGTH_SHORT).show()
                        viewModel.consumeToast()
                    }
                }

                when {
                    state.openChatCharacterId != null && chatSettingsOpen -> {
                        BackHandler { chatSettingsOpen = false }
                        SettingsScreen(
                            state = state,
                            initialTab = settingsTabIdx,
                            showBackButton = true,
                            onBack = { chatSettingsOpen = false },
                            onReconnectHost = viewModel::updateServerAddress,
                            onUpdateSettings = viewModel::updateSettingsPatch,
                            onUpdateSchedules = viewModel::updateSchedules,
                            onResetSchedules = viewModel::resetSchedules,
                            onSelectCharacter = viewModel::selectCharacterForEdit,
                            onUpdateCharacter = viewModel::updateCharacter,
                            onCreateCharacter = { name -> viewModel.createCharacter(name) },
                            onDeleteCharacter = { viewModel.deleteCharacter() },
                            onSaveLore = viewModel::saveLore,
                            onDeleteLore = viewModel::deleteLore,
                            onSearchLore = viewModel::searchLore,
                            onTestLlm = viewModel::testLlm,
                            onTriggerProactive = { mode, cid -> viewModel.triggerProactive(mode, cid) },
                            onRefreshLogs = viewModel::refreshDebugLogs,
                            onToggleSound = viewModel::toggleSound,
                            onToggleNotifications = viewModel::toggleNotifications,
                            onToggleBgService = viewModel::toggleBgService,
                            onSendTestNotification = viewModel::sendTestNotification,
                            onOpenNotifSettings = ::requestNotificationPermissionOrOpenSettings,
                            onScanLan = viewModel::scanLanPcs,
                            onQuickPair = viewModel::quickPairWithDiscoveredPc,
                            onPairQr = viewModel::pairWithQrPayload,
                            onPairManualCode = viewModel::pairWithManualCode,
                            onSaveEndpoints = viewModel::updateEndpoints,
                            onClearPairing = viewModel::clearPairing,
                            onTestSwitchEndpoint = viewModel::testAndSwitchEndpoint,
                        )
                    }

                    state.openChatCharacterId != null -> {
                        BackHandler { viewModel.closeCharacterChat() }
                        ChatScreen(
                            state = state,
                            wsConnected = wsConnected,
                            onBack = viewModel::closeCharacterChat,
                            onRetryLoad = {
                                state.openChatCharacterId?.let { viewModel.openCharacterChat(it) }
                            },
                            onSendMessage = viewModel::sendMessage,
                            onSaveLore = viewModel::saveLore,
                            onOpenSettings = { tab ->
                                settingsTabIdx = tab
                                chatSettingsOpen = true
                            },
                            onStartBoost = viewModel::startBoost,
                            onStopBoost = viewModel::stopBoost,
                            onOpenAttachment = viewModel::openAttachment,
                            onCloseAttachment = viewModel::closeAttachmentViewer,
                        )
                    }

                    else -> {
                        Scaffold(
                            containerColor = Color(0xFF111111),
                            bottomBar = {
                                LineBottomBar(
                                    selected = currentHomeTab,
                                    totalUnread = state.totalUnreadCount,
                                    onSelect = { tab ->
                                        currentHomeTab = tab
                                        if (tab == HomeTab.SETTINGS) settingsTabIdx = 0
                                    },
                                )
                            },
                        ) { innerPadding ->
                            Box(
                                modifier = Modifier
                                    .fillMaxSize()
                                    .padding(bottom = innerPadding.calculateBottomPadding()),
                            ) {
                                when (currentHomeTab) {
                                    HomeTab.TALK -> {
                                        TalkListScreen(
                                            state = state,
                                            wsConnected = wsConnected,
                                            onOpenChat = { cid ->
                                                chatSettingsOpen = false
                                                viewModel.openCharacterChat(cid)
                                            },
                                            onCreateCharacter = viewModel::createCharacter,
                                            onCreateGroup = viewModel::createGroup,
                                            onImportPreset = viewModel::importPreset,
                                            onToggleFlag = viewModel::toggleCharacterFlag,
                                            onEditCharacter = { cid ->
                                                viewModel.selectCharacterForEdit(cid)
                                                settingsTabIdx = 1
                                                currentHomeTab = HomeTab.SETTINGS
                                            },
                                            onClearHistory = { cid -> viewModel.clearHistory(cid) },
                                            onDeleteCharacter = { cid -> viewModel.deleteCharacter(cid) },
                                            onStartBoost = viewModel::startBoost,
                                            onStopBoost = viewModel::stopBoost,
                                            onRefresh = viewModel::bootstrap,
                                            onScanLan = viewModel::scanLanPcs,
                                            onQuickPair = viewModel::quickPairWithDiscoveredPc,
                                            onPairQr = viewModel::pairWithQrPayload,
                                            onPairManualCode = viewModel::pairWithManualCode,
                                            onSaveEndpoints = viewModel::updateEndpoints,
                                            onClearPairing = viewModel::clearPairing,
                                            onTestSwitchEndpoint = viewModel::testAndSwitchEndpoint,
                                        )
                                    }

                                    HomeTab.SETTINGS -> {
                                        SettingsScreen(
                                            state = state,
                                            initialTab = settingsTabIdx,
                                            showBackButton = false,
                                            onBack = { currentHomeTab = HomeTab.TALK },
                                            onReconnectHost = viewModel::updateServerAddress,
                                            onUpdateSettings = viewModel::updateSettingsPatch,
                                            onUpdateSchedules = viewModel::updateSchedules,
                                            onResetSchedules = viewModel::resetSchedules,
                                            onSelectCharacter = viewModel::selectCharacterForEdit,
                                            onUpdateCharacter = viewModel::updateCharacter,
                                            onCreateCharacter = { name -> viewModel.createCharacter(name) },
                                            onDeleteCharacter = { viewModel.deleteCharacter() },
                                            onSaveLore = viewModel::saveLore,
                                            onDeleteLore = viewModel::deleteLore,
                                            onSearchLore = viewModel::searchLore,
                                            onTestLlm = viewModel::testLlm,
                                            onTriggerProactive = { mode, cid -> viewModel.triggerProactive(mode, cid) },
                                            onRefreshLogs = viewModel::refreshDebugLogs,
                                            onToggleSound = viewModel::toggleSound,
                                            onToggleNotifications = viewModel::toggleNotifications,
                                            onToggleBgService = viewModel::toggleBgService,
                                            onSendTestNotification = viewModel::sendTestNotification,
                                            onOpenNotifSettings = ::requestNotificationPermissionOrOpenSettings,
                                            onScanLan = viewModel::scanLanPcs,
                                            onQuickPair = viewModel::quickPairWithDiscoveredPc,
                                            onPairQr = viewModel::pairWithQrPayload,
                                            onPairManualCode = viewModel::pairWithManualCode,
                                            onSaveEndpoints = viewModel::updateEndpoints,
                                            onClearPairing = viewModel::clearPairing,
                                            onTestSwitchEndpoint = viewModel::testAndSwitchEndpoint,
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun LineBottomBar(
    selected: HomeTab,
    totalUnread: Int,
    onSelect: (HomeTab) -> Unit,
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(Color(0xFF141416))
            .navigationBarsPadding(),
    ) {
        HorizontalDivider(color = LineBorder, thickness = 0.6.dp)
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .height(58.dp)
                .padding(horizontal = 24.dp),
            horizontalArrangement = Arrangement.SpaceAround,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            HomeTab.entries.forEach { tab ->
                val isSelected = selected == tab
                val tint = if (isSelected) LineTextPrimary else LineTextMuted
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .clip(RoundedCornerShape(10.dp))
                        .clickable { onSelect(tab) }
                        .padding(vertical = 4.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Box(contentAlignment = Alignment.TopEnd) {
                        Box(
                            modifier = Modifier.padding(horizontal = 12.dp, vertical = 2.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            when (tab) {
                                HomeTab.TALK -> TalkBubbleNavIcon(filled = isSelected, tint = tint)
                                HomeTab.SETTINGS -> Icon(
                                    Icons.Default.Settings,
                                    contentDescription = tab.label,
                                    tint = tint,
                                    modifier = Modifier.size(22.dp),
                                )
                            }
                        }

                        if (tab == HomeTab.TALK && totalUnread > 0) {
                            Box(
                                modifier = Modifier
                                    .offset(x = 4.dp, y = (-2).dp)
                                    .clip(RoundedCornerShape(999.dp))
                                    .background(LineRedBadge)
                                    .padding(horizontal = 5.dp, vertical = 1.dp),
                                contentAlignment = Alignment.Center,
                            ) {
                                Text(
                                    text = if (totalUnread > 999) "999+" else totalUnread.toString(),
                                    color = Color.White,
                                    fontSize = 9.sp,
                                    fontWeight = FontWeight.ExtraBold,
                                    lineHeight = 10.sp,
                                )
                            }
                        }
                    }
                    Spacer(Modifier.height(2.dp))
                    Text(
                        text = tab.label,
                        color = tint,
                        fontSize = 10.sp,
                        fontWeight = if (isSelected) FontWeight.Bold else FontWeight.Normal,
                    )
                }
            }
        }
    }
}

@Composable
private fun TalkBubbleNavIcon(filled: Boolean, tint: Color) {
    Canvas(modifier = Modifier.size(22.dp)) {
        val w = size.width
        val h = size.height
        val rectH = h * 0.72f
        if (filled) {
            drawRoundRect(
                color = tint,
                topLeft = Offset(w * 0.08f, h * 0.1f),
                size = Size(w * 0.84f, rectH),
                cornerRadius = CornerRadius(w * 0.24f, w * 0.24f),
            )
            val tail = Path().apply {
                moveTo(w * 0.28f, h * 0.78f)
                lineTo(w * 0.22f, h * 0.94f)
                lineTo(w * 0.45f, h * 0.80f)
                close()
            }
            drawPath(tail, color = tint)
        } else {
            drawRoundRect(
                color = tint,
                topLeft = Offset(w * 0.08f, h * 0.1f),
                size = Size(w * 0.84f, rectH),
                cornerRadius = CornerRadius(w * 0.24f, w * 0.24f),
                style = Stroke(width = 3.2f),
            )
        }
    }
}
