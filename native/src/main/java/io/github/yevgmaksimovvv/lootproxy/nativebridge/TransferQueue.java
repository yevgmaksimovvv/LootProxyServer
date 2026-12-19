package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import java.util.HashMap;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.function.BiPredicate;

final class TransferQueue<T> {
    private static final long REQUEST_INTERVAL_NANOS = 10_000_000_000L;
    private static final int FRAMES_PER_TICK = 4;
    private final Map<UUID, Iterator<T>> transfers = new LinkedHashMap<>();
    private final Map<UUID, Long> lastRequest = new HashMap<>();
    private long retries;

    int active() { return transfers.size(); }
    long retries() { return retries; }
    void resetRetries() { retries = 0; }

    void request(UUID id, List<T> snapshot, long now) {
        Long last = lastRequest.get(id);
        if (snapshot.isEmpty() || (last != null && now - last < REQUEST_INTERVAL_NANOS)) return;
        if (last != null) retries++;
        lastRequest.put(id, now);
        // A retry starts a fresh stream; the client may have discarded previous chunks.
        transfers.remove(id);
        transfers.put(id, snapshot.iterator());
    }

    void sendTick(BiPredicate<UUID, T> send) {
        for (int i = 0; i < FRAMES_PER_TICK && !transfers.isEmpty(); i++) {
            var entry = transfers.entrySet().iterator().next();
            UUID id = entry.getKey();
            var frames = entry.getValue();
            transfers.remove(id);
            if (frames.hasNext() && send.test(id, frames.next()) && frames.hasNext()) {
                transfers.put(id, frames);
            }
        }
    }

    void forget(UUID id) {
        transfers.remove(id);
        lastRequest.remove(id);
    }

    void clearTransfers() {
        transfers.clear();
    }

    void clear() {
        transfers.clear();
        lastRequest.clear();
        resetRetries();
    }
}
