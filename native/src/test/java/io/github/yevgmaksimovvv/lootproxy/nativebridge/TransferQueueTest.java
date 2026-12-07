package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;

class TransferQueueTest {
    private static final UUID A = new UUID(0, 1);
    private static final UUID B = new UUID(0, 2);
    private static final long SECOND = 1_000_000_000L;

    @Test
    void clientRetryAfterTimeoutRestartsWithCurrentSnapshot() {
        var queue = new TransferQueue<String>();
        var sent = new ArrayList<String>();
        queue.request(A, List.of("old-start", "old-0", "old-1", "old-2", "old-done"), 0);
        queue.sendTick((id, frame) -> sent.add(frame));
        assertEquals(List.of("old-start", "old-0", "old-1", "old-2"), sent);
        sent.clear();
        queue.request(A, List.of("new-start", "new-0", "new-done"), 30 * SECOND);
        queue.sendTick((id, frame) -> sent.add(frame));
        assertEquals(List.of("new-start", "new-0", "new-done"), sent);
    }

    @Test
    void earlyDuplicateDoesNotInterruptTransferAndClientsShareBudget() {
        var queue = new TransferQueue<String>();
        var sent = new ArrayList<String>();
        queue.request(A, List.of("a0", "a1", "a2"), 0);
        queue.request(A, List.of("wrong"), SECOND);
        queue.request(B, List.of("b0", "b1", "b2"), SECOND);
        queue.sendTick((id, frame) -> sent.add(frame));
        assertEquals(List.of("a0", "b0", "a1", "b1"), sent);
        sent.clear();
        queue.sendTick((id, frame) -> sent.add(frame));
        assertEquals(List.of("a2", "b2"), sent);
    }

    @Test
    void disconnectReleasesTransferAndCooldown() {
        var queue = new TransferQueue<String>();
        var sent = new ArrayList<String>();
        queue.request(A, List.of("old"), 0);
        queue.forget(A);
        queue.request(A, List.of("new"), SECOND);
        queue.sendTick((id, frame) -> sent.add(frame));
        assertEquals(List.of("new"), sent);
    }

    @Test
    void overlappingSnapshotsRemainCoherentAcrossTicks() {
        var queue = new TransferQueue<String>();
        var a = new ArrayList<String>();
        var b = new ArrayList<String>();
        var old = List.of("old-start", "old-0", "old-1", "old-2", "old-done");
        var current = List.of("new-start", "new-0", "new-1", "new-done");
        queue.request(A, old, 0);
        queue.sendTick((id, frame) -> a.add(frame));
        queue.request(B, current, SECOND);
        queue.request(A, current, 10 * SECOND - 1);
        for (int i = 0; i < 3; i++) {
            queue.sendTick((id, frame) -> (id.equals(A) ? a : b).add(frame));
        }
        assertEquals(old, a);
        assertEquals(current, b);
    }

    @Test
    void retryAtExactCooldownBoundaryReplacesRemainingGeneration() {
        var queue = new TransferQueue<String>();
        var sent = new ArrayList<String>();
        queue.request(A, List.of("old-start", "old-0", "old-1", "old-2", "old-done"), 0);
        queue.sendTick((id, frame) -> sent.add(frame));
        sent.clear();
        queue.request(A, List.of("new-start", "new-done"), 10 * SECOND);
        queue.sendTick((id, frame) -> sent.add(frame));
        assertEquals(List.of("new-start", "new-done"), sent);
    }

    @Test
    void failedRebuildClearsAllPendingStreamsAndEmptyRequestsDoNotConsumeCooldown() {
        var queue = new TransferQueue<String>();
        var sent = new ArrayList<String>();
        queue.request(A, List.of("old-start", "old-done"), 0);
        queue.request(B, List.of("old-start", "old-done"), 0);
        queue.clearTransfers();
        queue.request(A, List.of(), 10 * SECOND);
        queue.sendTick((id, frame) -> sent.add(frame));
        assertEquals(List.of(), sent);
        queue.request(A, List.of("recovered"), 10 * SECOND);
        queue.sendTick((id, frame) -> sent.add(frame));
        assertEquals(List.of("recovered"), sent);
    }

    @Test
    void failedSendDropsRemainingFrames() {
        var queue = new TransferQueue<String>();
        var sent = new ArrayList<String>();
        queue.request(A, List.of("start", "chunk", "done"), 0);
        queue.sendTick((id, frame) -> {
            sent.add(frame);
            return false;
        });
        queue.sendTick((id, frame) -> sent.add(frame));
        assertEquals(List.of("start"), sent);
    }
}
