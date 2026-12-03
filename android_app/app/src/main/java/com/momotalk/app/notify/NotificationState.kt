package com.momotalk.app.notify

/** Process-wide foreground tracking and message-ID deduplication across UI & background sync. */
object NotificationState {
    @Volatile
    var isAppInForeground: Boolean = false

    @Volatile
    var openChatCharacterId: Int? = null

    private val lock = Any()
    private val recentIds = ArrayDeque<Int>(210)
    private val seenIdSet = HashSet<Int>(256)

    fun shouldNotify(characterId: Int): Boolean {
        return !(isAppInForeground && openChatCharacterId == characterId)
    }

    /** Returns true if this positive messageId has not yet been notified in this process. */
    fun markNotifiedIfNew(messageId: Int): Boolean {
        if (messageId <= 0) return true
        synchronized(lock) {
            if (!seenIdSet.add(messageId)) {
                return false
            }
            recentIds.addLast(messageId)
            while (recentIds.size > 200) {
                val oldest = recentIds.removeFirst()
                seenIdSet.remove(oldest)
            }
            return true
        }
    }
}
