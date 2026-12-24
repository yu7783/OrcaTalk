package com.orcatalk.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilterChip
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.orcatalk.app.data.LiveStatus
import com.orcatalk.app.ui.theme.OrcaAccent
import com.orcatalk.app.ui.theme.OrcaSurface
import com.orcatalk.app.ui.theme.OrcaTextPrimary
import com.orcatalk.app.ui.theme.OrcaTextSecondary

@Composable
fun BoostBanner(
    status: LiveStatus,
    onStop: () -> Unit,
) {
    if (!status.boostActive) return
    val targetLabel = status.boostCharacterName.ifBlank { "全キャラ" }
    val iv = status.boostIntervalMinutes
    val ivLabel = if (iv < 1.0) "${(iv * 60).toInt()}秒間隔" else "${iv.toInt()}分間隔"
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(Color(0xFF2B1B10))
            .padding(horizontal = 14.dp, vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Text(
            text = "🔥 おしゃべり中: $targetLabel | 残${status.boostRemainingMinutes.toInt()}分 ($ivLabel)",
            color = Color(0xFFFED7AA),
            fontSize = 11.5.sp,
            fontWeight = FontWeight.Bold,
            modifier = Modifier.weight(1f),
        )
        Button(
            onClick = onStop,
            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFEA580C)),
            modifier = Modifier.height(26.dp),
        ) {
            Text("停止", color = Color.White, fontSize = 11.sp, fontWeight = FontWeight.Bold)
        }
    }
}

@Composable
fun BoostConfigDialog(
    state: OrcaUiState,
    defaultCharacterId: Int?,
    onDismiss: () -> Unit,
    onStart: (durationMinutes: Int, characterId: Int?, intervalMinutes: Double, fireImmediately: Boolean) -> Unit,
    onStop: () -> Unit,
) {
    var duration by remember { mutableIntStateOf(30) }
    var targetCid by remember(defaultCharacterId) { mutableStateOf(defaultCharacterId) }
    var intervalMin by remember { mutableDoubleStateOf(1.0) }
    var fireNow by remember { mutableStateOf(true) }

    AlertDialog(
        containerColor = OrcaSurface,
        onDismissRequest = onDismiss,
        title = {
            Text(
                "🔥 おしゃべりブーストモード",
                color = OrcaTextPrimary,
                fontWeight = FontWeight.ExtraBold,
                fontSize = 16.sp,
            )
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    "全キャラを選ぶと、いろんなキャラが交代でどんどん話しかけてきます。",
                    color = OrcaTextSecondary,
                    fontSize = 12.sp,
                )

                Text("話しかける対象", color = OrcaTextPrimary, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    item {
                        FilterChip(
                            selected = targetCid == null,
                            onClick = { targetCid = null },
                            label = { Text("全キャラ", fontSize = 12.sp) },
                        )
                    }
                    items(state.characters, key = { it.id }) { c ->
                        FilterChip(
                            selected = targetCid == c.id,
                            onClick = { targetCid = c.id },
                            label = { Text(c.name, fontSize = 12.sp) },
                        )
                    }
                }

                Text("継続時間", color = OrcaTextPrimary, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    listOf(15, 30, 60, 120).forEach { mins ->
                        FilterChip(
                            selected = duration == mins,
                            onClick = { duration = mins },
                            label = { Text("${mins}分", fontSize = 12.sp) },
                        )
                    }
                }

                Text("話しかけペース", color = OrcaTextPrimary, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    listOf(0.5 to "30秒", 1.0 to "1分", 2.0 to "2分", 3.0 to "3分").forEach { (iv, lbl) ->
                        FilterChip(
                            selected = intervalMin == iv,
                            onClick = { intervalMin = iv },
                            label = { Text(lbl, fontSize = 12.sp) },
                        )
                    }
                }

                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = fireNow, onCheckedChange = { fireNow = it })
                    Text("開始直後に1通目を送る", color = OrcaTextPrimary, fontSize = 12.5.sp)
                }
            }
        },
        confirmButton = {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (state.status.boostActive) {
                    OutlinedButton(onClick = {
                        onStop()
                        onDismiss()
                    }) { Text("停止", color = Color(0xFFFB923C)) }
                }
                Button(
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFEA580C)),
                    onClick = {
                        onStart(duration, targetCid, intervalMin, fireNow)
                        onDismiss()
                    },
                ) { Text("🔥 開始", color = Color.White, fontWeight = FontWeight.Bold) }
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("閉じる", color = OrcaTextSecondary) }
        },
    )
}
