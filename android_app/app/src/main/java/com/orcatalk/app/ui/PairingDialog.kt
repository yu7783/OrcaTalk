package com.orcatalk.app.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import com.orcatalk.app.data.DiscoveredPc
import com.orcatalk.app.ui.theme.OrcaBorder
import com.orcatalk.app.ui.theme.OrcaAccent
import com.orcatalk.app.ui.theme.OrcaBadge
import com.orcatalk.app.ui.theme.OrcaSurface
import com.orcatalk.app.ui.theme.OrcaSurfaceElevated
import com.orcatalk.app.ui.theme.OrcaTextPrimary
import com.orcatalk.app.ui.theme.OrcaTextSecondary

@Composable
fun PairingAndConnectionDialog(
    state: OrcaUiState,
    onDismiss: () -> Unit,
    onScanLan: () -> Unit,
    onQuickPair: (DiscoveredPc) -> Unit,
    onPairQr: (String) -> Unit,
    onPairManualCode: (serverUrl: String, code: String) -> Unit,
    onSaveEndpoints: (lanUrl: String, remoteUrl: String) -> Unit,
    onClearPairing: () -> Unit,
    onTestSwitchEndpoint: () -> Unit = {},
) {
    val firstDiscovered = state.discoveredPcs.firstOrNull()
    var manualUrl by remember(state.lanUrl, state.remoteUrl, firstDiscovered?.lanUrl) {
        mutableStateOf(
            firstDiscovered?.lanUrl?.ifBlank { null }
                ?: state.remoteUrl.ifBlank { state.lanUrl }
        )
    }
    var manualCode by remember { mutableStateOf("") }
    var lanInput by remember(state.lanUrl) { mutableStateOf(state.lanUrl) }
    var remoteInput by remember(state.remoteUrl) { mutableStateOf(state.remoteUrl) }
    var showAdvanced by remember { mutableStateOf(false) }

    LaunchedEffect(Unit) {
        onScanLan()
    }

    val qrLauncher = rememberLauncherForActivityResult(ScanContract()) { result ->
        val raw = result.contents
        if (!raw.isNullOrBlank()) {
            onPairQr(raw)
            onDismiss()
        }
    }

    AlertDialog(
        containerColor = OrcaSurface,
        onDismissRequest = onDismiss,
        title = {
            Text(
                "📱 PCと接続・ペアリング",
                color = OrcaTextPrimary,
                fontWeight = FontWeight.ExtraBold,
                fontSize = 16.sp,
            )
        },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Surface(
                    color = OrcaSurfaceElevated,
                    shape = RoundedCornerShape(12.dp),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(
                        modifier = Modifier.padding(10.dp),
                        verticalArrangement = Arrangement.spacedBy(3.dp),
                    ) {
                        Text(
                            text = if (state.isPaired) "🔒 ペアリング済み (${state.activeEndpointLabel})" else "⚠️ 未ペアリング",
                            color = if (state.isPaired) OrcaAccent else Color(0xFFF59E0B),
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        Text(
                            text = state.activeUrl,
                            color = OrcaTextSecondary,
                            fontSize = 11.sp,
                        )
                        Text(
                            text = "外出先URL: ${state.remoteUrl.ifBlank { "未登録（PC側でHTTPSトンネルを起動して同期）" }}",
                            color = if (state.remoteUrl.isNotBlank()) OrcaAccent else OrcaTextSecondary,
                            fontSize = 10.5.sp,
                        )
                    }
                }

                OutlinedButton(
                    modifier = Modifier.fillMaxWidth(),
                    onClick = onTestSwitchEndpoint,
                ) {
                    Text("🔄 自宅/外出先 自動切替チェック", color = OrcaTextPrimary, fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                }

                // 1. 1-Tap LAN Auto-Discovery
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text("Wi-Fi内のPCを自動検出", color = OrcaTextPrimary, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                    TextButton(onClick = onScanLan) {
                        Text(if (state.isDiscovering) "検索中..." else "🔄 再検索", color = OrcaAccent, fontSize = 11.5.sp)
                    }
                }

                if (state.discoveredPcs.isNotEmpty()) {
                    state.discoveredPcs.forEach { pc ->
                        Button(
                            colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
                            modifier = Modifier.fillMaxWidth(),
                            onClick = {
                                onQuickPair(pc)
                                onDismiss()
                            },
                        ) {
                            Text(
                                text = if (pc.pairingOpen) "⚡ ${pc.pcName} にワンタップ接続"
                                else "⚡ ${pc.pcName} に接続（PC側を待機中にして実行）",
                                color = Color.White,
                                fontWeight = FontWeight.ExtraBold,
                                fontSize = 12.sp,
                            )
                        }
                    }
                } else {
                    Text(
                        text = if (state.isDiscovering) "同じWi-Fi内のPCを探しています..."
                        else "PC側で「📱 スマホと簡単接続」を開いて「🔄 再検索」を押すとワンタップ接続できます。",
                        color = OrcaTextSecondary,
                        fontSize = 11.sp,
                    )
                }

                // 2. QR Scan
                OutlinedButton(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(42.dp),
                    onClick = {
                        val opts = ScanOptions().apply {
                            setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                            setPrompt("PC画面のQRコードをスキャン")
                            setBeepEnabled(true)
                            setOrientationLocked(false)
                        }
                        qrLauncher.launch(opts)
                    },
                ) {
                    Text("📷 QRコードをスキャン（外出先URLも自動登録）", color = OrcaAccent, fontWeight = FontWeight.Bold, fontSize = 12.sp)
                }

                HorizontalDivider(color = OrcaBorder)

                // 3. 6-digit code
                Row(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    OutlinedTextField(
                        value = manualCode,
                        onValueChange = { manualCode = it },
                        label = { Text("6桁コード") },
                        singleLine = true,
                        modifier = Modifier.weight(1f),
                    )
                    Button(
                        colors = ButtonDefaults.buttonColors(containerColor = OrcaAccent),
                        onClick = {
                            val txt = manualCode.trim()
                            if (txt.startsWith("orcatalk://", ignoreCase = true)) {
                                onPairQr(txt)
                                onDismiss()
                            } else if (txt.isNotBlank()) {
                                onPairManualCode(manualUrl.trim(), txt)
                                onDismiss()
                            }
                        },
                    ) { Text("接続", color = Color.White) }
                }

                // 4. Collapsible advanced URL settings
                TextButton(
                    onClick = { showAdvanced = !showAdvanced },
                    modifier = Modifier.align(Alignment.Start),
                ) {
                    Text(
                        text = if (showAdvanced) "▲ 詳細設定を閉じる" else "▼ URL手動入力・ペアリング解除",
                        color = OrcaTextSecondary,
                        fontSize = 11.5.sp,
                    )
                }

                if (showAdvanced) {
                    OutlinedTextField(
                        value = manualUrl,
                        onValueChange = { manualUrl = it },
                        label = { Text("認証先URL") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = lanInput,
                        onValueChange = { lanInput = it },
                        label = { Text("自宅LAN URL") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = remoteInput,
                        onValueChange = { remoteInput = it },
                        label = { Text("外出先HTTPS URL") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        if (state.isPaired) {
                            TextButton(onClick = onClearPairing) {
                                Text("ペアリング解除", color = OrcaBadge, fontSize = 12.sp)
                            }
                        } else {
                            Spacer(Modifier)
                        }
                        OutlinedButton(onClick = {
                            onSaveEndpoints(lanInput, remoteInput)
                            onDismiss()
                        }) {
                            Text("URL保存", color = OrcaAccent, fontSize = 12.sp)
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) { Text("閉じる", color = OrcaTextSecondary) }
        },
    )
}
