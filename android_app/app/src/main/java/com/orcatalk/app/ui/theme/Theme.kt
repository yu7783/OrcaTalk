package com.orcatalk.app.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val OrcaBg = Color(0xFF0D151C)
val OrcaSurface = Color(0xFF16212B)
val OrcaSurfaceElevated = Color(0xFF1F2C38)
val OrcaBorder = Color(0xFF2B3A48)
val OrcaAccent = Color(0xFF2FA9BF)
val OrcaAccentDark = Color(0xFF1C879B)
val OrcaBadge = Color(0xFFF04452)
val OrcaTextPrimary = Color(0xFFF4F5F7)
val OrcaTextSecondary = Color(0xFF8E9299)
val OrcaTextMuted = Color(0xFF686C73)

val OrcaAvatarDefault = Color(0xFF2391A6)
val ChatBg = OrcaBg
val UserBubbleColor = OrcaAccent
val CharBubbleColor = Color(0xFF22303D)
val TextMain = OrcaTextPrimary
val TextSub = OrcaTextSecondary
val LevelHigh = Color(0xFF2FA9BF)
val LevelMedium = Color(0xFFF59E0B)
val LevelLow = Color(0xFF64748B)

private val DarkColors = darkColorScheme(
    primary = OrcaAccent,
    onPrimary = Color.White,
    secondary = OrcaAvatarDefault,
    background = OrcaBg,
    surface = OrcaSurface,
    surfaceVariant = OrcaSurfaceElevated,
    onBackground = OrcaTextPrimary,
    onSurface = OrcaTextPrimary,
    onSurfaceVariant = OrcaTextSecondary,
    outline = OrcaBorder,
)

@Composable
fun OrcaTalkTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = DarkColors,
        content = content,
    )
}
