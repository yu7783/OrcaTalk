package com.momotalk.app.notify

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.app.RemoteInput
import com.momotalk.app.data.MomoApiClient
import com.momotalk.app.data.ServerPrefs
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/** Handles inline Direct Reply and Mark-as-Read actions directly from the notification shade. */
class DirectReplyReceiver : BroadcastReceiver() {
    companion object {
        const val ACTION_REPLY = "com.momotalk.app.ACTION_DIRECT_REPLY"
        const val ACTION_MARK_READ = "com.momotalk.app.ACTION_MARK_READ"
    }

    override fun onReceive(context: Context, intent: Intent) {
        val characterId = intent.getIntExtra(NotificationHelper.EXTRA_CHARACTER_ID, -1)
        if (characterId <= 0) return

        val action = intent.action
        val pendingResult = goAsync()
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        val prefs = ServerPrefs(context)
        val api = MomoApiClient(prefs, scope, context)
        val notifier = NotificationHelper(context)

        scope.launch {
            try {
                if (api.isCellularOnly() && prefs.remoteUrl.isNotBlank() && prefs.httpBaseUrl() == prefs.lanUrl) {
                    runCatching { api.probeAndSelectEndpoint() }
                }
                when (action) {
                    ACTION_REPLY -> {
                        val bundle = RemoteInput.getResultsFromIntent(intent)
                        val replyText = bundle?.getCharSequence(NotificationHelper.KEY_TEXT_REPLY)
                            ?.toString()
                            ?.trim()
                            .orEmpty()
                        if (replyText.isNotEmpty()) {
                            runCatching { api.markCharacterSeen(characterId) }
                            val sent = runCatching { api.sendMessageHttp(characterId, replyText) }.isSuccess
                            if (sent) {
                                notifier.appendUserReplyAndRefresh(characterId, replyText)
                            }
                        }
                    }
                    ACTION_MARK_READ -> {
                        runCatching { api.markCharacterSeen(characterId) }
                        notifier.cancelRoomNotification(characterId)
                    }
                }
            } finally {
                pendingResult.finish()
            }
        }
    }
}
