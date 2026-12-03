package com.momotalk.app.notify

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.momotalk.app.data.ServerPrefs

/** Restarts background notification listener after device reboot or app update. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val act = intent.action ?: return
        if (act == Intent.ACTION_BOOT_COMPLETED || act == Intent.ACTION_MY_PACKAGE_REPLACED) {
            val prefs = ServerPrefs(context)
            if (prefs.notificationsEnabled && prefs.bgServiceEnabled) {
                MomoSyncService.start(context)
            }
        }
    }
}
