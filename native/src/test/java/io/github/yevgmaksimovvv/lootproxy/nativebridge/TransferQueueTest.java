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
