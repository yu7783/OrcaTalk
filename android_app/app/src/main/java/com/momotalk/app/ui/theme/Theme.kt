package com.momotalk.app.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val LineBg = Color(0xFF111111)
val LineSurface = Color(0xFF1A1B1E)
val LineSurfaceElevated = Color(0xFF23252A)
val LineBorder = Color(0xFF2E3036)
val LineGreen = Color(0xFF06C755)
val LineGreenDark = Color(0xFF05A847)
val LineRedBadge = Color(0xFFF04452)
val LineTextPrimary = Color(0xFFF4F5F7)
val LineTextSecondary = Color(0xFF8E9299)
val LineTextMuted = Color(0xFF686C73)

val MomoPink = Color(0xFFFB90A5)
val MomoPinkDark = LineGreen
val ChatBg = LineBg
val UserBubbleColor = LineGreen
val CharBubbleColor = Color(0xFF26272B)
val TextMain = LineTextPrimary
val TextSub = LineTextSecondary
val LevelHigh = Color(0xFF06C755)
val LevelMedium = Color(0xFFF59E0B)
val LevelLow = Color(0xFF64748B)

private val DarkColors = darkColorScheme(
    primary = LineGreen,
    onPrimary = Color.White,
    secondary = MomoPink,
    background = LineBg,
    surface = LineSurface,
    surfaceVariant = LineSurfaceElevated,
    onBackground = LineTextPrimary,
    onSurface = LineTextPrimary,
    onSurfaceVariant = LineTextSecondary,
    outline = LineBorder,
)

@Composable
fun MomoTalkTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = DarkColors,
        content = content,
    )
}
