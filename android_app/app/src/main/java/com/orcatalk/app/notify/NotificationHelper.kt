package com.orcatalk.app.notify

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.Rect
import android.media.RingtoneManager
import android.os.Build
import android.util.Base64
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.Person
import androidx.core.app.RemoteInput
import androidx.core.content.ContextCompat
import androidx.core.graphics.drawable.IconCompat
import com.orcatalk.app.MainActivity
import com.orcatalk.app.R
import com.orcatalk.app.data.CharacterProfile

private data class NotifMessageItem(
    val senderName: String,
    val body: String,
    val timestamp: Long,
    val isSelf: Boolean,
    val avatarImage: String,
    val avatarText: String,
    val avatarColor: String,
)

class NotificationHelper(private val context: Context) {
    companion object {
        const val CHANNEL_ID = "orcatalk_messages"
        const val BG_CHANNEL_ID = "orcatalk_bg_sync"
        const val FG_NOTIF_ID = 9001
        const val ROOM_NOTIF_BASE = 10000
        const val EXTRA_CHARACTER_ID = "extra_character_id"
        const val KEY_TEXT_REPLY = "key_text_reply"

        private val historyLock = Any()
        private val roomHistory = HashMap<Int, ArrayDeque<NotifMessageItem>>()
        private val roomMeta = HashMap<Int, Pair<String, Boolean>>() // characterId -> (roomName, isGroup)
    }

    init {
        createChannels()
    }

    private fun createChannels() {
        val manager = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val msgChannel = NotificationChannel(
            CHANNEL_ID,
            "OrcaTalk メッセージ通知",
            NotificationManager.IMPORTANCE_HIGH,
        ).apply {
            description = "キャラクターからのリアルタイム着信通知"
            enableVibration(true)
            setShowBadge(true)
        }
        val bgChannel = NotificationChannel(
            BG_CHANNEL_ID,
            "バックグラウンド受信待機",
            NotificationManager.IMPORTANCE_MIN,
        ).apply {
            description = "アプリを閉じている間もPCから着信を受け取るための常駐通知"
            enableVibration(false)
            setSound(null, null)
            setShowBadge(false)
        }
        manager.createNotificationChannel(msgChannel)
        manager.createNotificationChannel(bgChannel)
    }

    fun hasNotificationPermission(): Boolean {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) return false
        }
        return NotificationManagerCompat.from(context).areNotificationsEnabled()
    }

    fun playChime() {
        runCatching {
            val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)
            val ringtone = RingtoneManager.getRingtone(context, uri)
            ringtone?.play()
        }
    }

    fun cancelRoomNotification(characterId: Int) {
        synchronized(historyLock) {
            roomHistory.remove(characterId)
        }
        NotificationManagerCompat.from(context).cancel(ROOM_NOTIF_BASE + characterId)
    }

    fun buildForegroundSyncNotification(connected: Boolean, modeLabel: String = ""): Notification {
        val launchIntent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pi = PendingIntent.getActivity(
            context,
            FG_NOTIF_ID,
            launchIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val statusText = if (connected) {
            if (modeLabel.isNotBlank()) "$modeLabel に接続中・着信待機しています"
            else "PCハブに接続中・着信待機しています"
        } else {
            "PCハブへ再接続中…"
        }
        return NotificationCompat.Builder(context, BG_CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_orcatalk)
            .setColor(0xFF2391A6.toInt())
            .setContentTitle("OrcaTalk 受信待機")
            .setContentText(statusText)
            .setOngoing(true)
            .setSilent(true)
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setContentIntent(pi)
            .build()
    }

    fun showMessageNotification(
        characterId: Int,
        roomName: String,
        senderName: String,
        body: String,
        avatarImage: String = "",
        avatarText: String = "",
        avatarColor: String = "#2391A6",
        isGroup: Boolean = false,
        playSound: Boolean = true,
        messageId: Int = 0,
    ) {
        if (!hasNotificationPermission()) return
        if (messageId > 0 && !NotificationState.markNotifiedIfNew(messageId)) return

        val item = NotifMessageItem(
            senderName = senderName.ifBlank { roomName },
            body = body,
            timestamp = System.currentTimeMillis(),
            isSelf = false,
            avatarImage = avatarImage,
            avatarText = avatarText.ifBlank { senderName.take(1).ifBlank { "M" } },
            avatarColor = avatarColor,
        )
        val snapshot: List<NotifMessageItem>
        synchronized(historyLock) {
            roomMeta[characterId] = roomName to isGroup
            val q = roomHistory.getOrPut(characterId) { ArrayDeque() }
            q.addLast(item)
            while (q.size > 6) q.removeFirst()
            snapshot = q.toList()
        }
        postRoomNotification(characterId, roomName, isGroup, snapshot, silent = !playSound)
    }

    fun appendUserReplyAndRefresh(characterId: Int, replyText: String) {
        if (!hasNotificationPermission()) return
        val snapshot: List<NotifMessageItem>
        val meta: Pair<String, Boolean>
        synchronized(historyLock) {
            meta = roomMeta[characterId] ?: ("OrcaTalk" to false)
            val q = roomHistory.getOrPut(characterId) { ArrayDeque() }
            q.addLast(
                NotifMessageItem(
                    senderName = "あなた",
                    body = replyText,
                    timestamp = System.currentTimeMillis(),
                    isSelf = true,
                    avatarImage = "",
                    avatarText = "私",
                    avatarColor = "#2FA9BF",
                )
            )
            while (q.size > 6) q.removeFirst()
            snapshot = q.toList()
        }
        postRoomNotification(characterId, meta.first, meta.second, snapshot, silent = true)
    }

    fun showTestNotification(character: CharacterProfile?): Boolean {
        if (!hasNotificationPermission()) return false
        val cid = character?.id ?: 1
        val name = character?.name ?: "ミナト"
        val isGrp = character?.isGroup == true
        val sender = if (isGrp) "ハル" else name
        showMessageNotification(
            characterId = cid,
            roomName = name,
            senderName = sender,
            body = if (isGrp) "通知テスト届いた？みんな待ってるよー！" else "通知テストです。問題なく届いていますか？",
            avatarImage = character?.avatarImage.orEmpty(),
            avatarText = character?.avatarText ?: name.take(1),
            avatarColor = character?.avatarColor ?: "#4A90E2",
            isGroup = isGrp,
            playSound = true,
            messageId = 0,
        )
        return true
    }

    private fun postRoomNotification(
        characterId: Int,
        roomName: String,
        isGroup: Boolean,
        items: List<NotifMessageItem>,
        silent: Boolean,
    ) {
        val openIntent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            putExtra(EXTRA_CHARACTER_ID, characterId)
        }
        val openPi = PendingIntent.getActivity(
            context,
            ROOM_NOTIF_BASE + characterId,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val replyFlags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE
        } else {
            PendingIntent.FLAG_UPDATE_CURRENT
        }
        val replyIntent = Intent(context, DirectReplyReceiver::class.java).apply {
            action = DirectReplyReceiver.ACTION_REPLY
            putExtra(EXTRA_CHARACTER_ID, characterId)
        }
        val replyPi = PendingIntent.getBroadcast(
            context,
            ROOM_NOTIF_BASE * 2 + characterId,
            replyIntent,
            replyFlags,
        )
        val remoteInput = RemoteInput.Builder(KEY_TEXT_REPLY)
            .setLabel("返信を入力…")
            .build()
        val replyAction = NotificationCompat.Action.Builder(
            R.drawable.ic_stat_orcatalk,
            "返信",
            replyPi,
        )
            .addRemoteInput(remoteInput)
            .setAllowGeneratedReplies(true)
            .build()

        val markReadIntent = Intent(context, DirectReplyReceiver::class.java).apply {
            action = DirectReplyReceiver.ACTION_MARK_READ
            putExtra(EXTRA_CHARACTER_ID, characterId)
        }
        val markReadPi = PendingIntent.getBroadcast(
            context,
            ROOM_NOTIF_BASE * 3 + characterId,
            markReadIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val markReadAction = NotificationCompat.Action.Builder(
            R.drawable.ic_stat_orcatalk,
            "既読にする",
            markReadPi,
        ).build()

        val selfPerson = Person.Builder()
            .setName("あなた")
            .setKey("self")
            .build()

        val style = NotificationCompat.MessagingStyle(selfPerson)
            .setGroupConversation(isGroup)
        if (isGroup) {
            style.setConversationTitle(roomName)
        }

        val personCache = HashMap<String, Person>()
        val avatarCache = HashMap<String, Bitmap>()
        var latestAvatar: Bitmap? = null
        for (it in items) {
            if (it.isSelf) {
                style.addMessage(it.body, it.timestamp, selfPerson)
            } else {
                val p = personCache.getOrPut(it.senderName) {
                    val bmp = _buildCircularAvatarBitmap(it.avatarImage, it.avatarText, it.avatarColor)
                    avatarCache[it.senderName] = bmp
                    Person.Builder()
                        .setName(it.senderName)
                        .setKey("char_${characterId}_${it.senderName}")
                        .setIcon(IconCompat.createWithBitmap(bmp))
                        .build()
                }
                latestAvatar = avatarCache[it.senderName]
                style.addMessage(it.body, it.timestamp, p)
            }
        }
        val latest = items.lastOrNull()
        val builder = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_orcatalk)
            .setColor(0xFF2391A6.toInt())
            .setContentTitle(roomName)
            .setContentText(latest?.body.orEmpty())
            .setStyle(style)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setOnlyAlertOnce(silent)
            .setSilent(silent)
            .setContentIntent(openPi)
            .addAction(replyAction)
            .addAction(markReadAction)

        if (latestAvatar != null) {
            builder.setLargeIcon(latestAvatar)
        }

        NotificationManagerCompat.from(context).notify(
            ROOM_NOTIF_BASE + characterId,
            builder.build(),
        )
    }

    private fun _buildCircularAvatarBitmap(
        avatarImage: String,
        avatarText: String,
        avatarColorHex: String,
    ): Bitmap {
        val size = 128
        val out = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(out)

        if (avatarImage.isNotBlank()) {
            val decoded = runCatching {
                val b64 = avatarImage.substringAfter(",", avatarImage)
                val bytes = Base64.decode(b64, Base64.DEFAULT)
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
            }.getOrNull()
            if (decoded != null) {
                val minSide = minOf(decoded.width, decoded.height)
                val sx = (decoded.width - minSide) / 2
                val sy = (decoded.height - minSide) / 2
                val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
                val r = size / 2f
                canvas.drawARGB(0, 0, 0, 0)
                canvas.drawCircle(r, r, r, paint)
                paint.xfermode = PorterDuffXfermode(PorterDuff.Mode.SRC_IN)
                val src = Rect(sx, sy, sx + minSide, sy + minSide)
                val dst = Rect(0, 0, size, size)
                canvas.drawBitmap(decoded, src, dst, paint)
                return out
            }
        }

        val bgInt = runCatching { Color.parseColor(avatarColorHex.ifBlank { "#2391A6" }) }
            .getOrElse { Color.parseColor("#2391A6") }
        val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = bgInt }
        val r = size / 2f
        canvas.drawCircle(r, r, r, bgPaint)

        val txtPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = size * 0.48f
            isFakeBoldText = true
            textAlign = Paint.Align.CENTER
        }
        val ch = avatarText.take(1).ifBlank { "M" }
        val y = r - (txtPaint.descent() + txtPaint.ascent()) / 2f
        canvas.drawText(ch, r, y, txtPaint)
        return out
    }
}
