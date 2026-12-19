package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

class TransferInterruptionTest {
    private static final UUID A = new UUID(0, 1);
    private static final UUID B = new UUID(0, 2);
    private static final UUID C = new UUID(0, 3);
    private static final long COOLDOWN = 10_000_000_000L;
    private static final List<String> OLD = List.of("start", "a", "b", "c", "d", "done");
    private static final List<String> NEW = List.of("start", "x", "y", "done");

    @Test
    void channelLossConsumesOneSlotAndKeepsCooldownWhileQuitForgetsIt() {
        var queue = new TransferQueue<String>();
        for (var player : List.of(A, B, C)) queue.request(player, OLD, 0);
        var sent = new ArrayList<String>();
        queue.sendTick((id, frame) -> {
            sent.add(id.getLeastSignificantBits() + frame);
            return !id.equals(A);
        });
        assertEquals(List.of("1start", "2start", "3start", "2a"), sent);
        assertEquals(2, queue.active());
        queue.forget(C);
        queue.request(C, NEW, 1);
        queue.request(A, NEW, COOLDOWN - 1);
        assertEquals(2, queue.active());
        assertEquals(0, queue.retries());
        queue.request(A, NEW, COOLDOWN);
        assertEquals(3, queue.active());
        assertEquals(1, queue.retries());
        sent.clear();
        queue.sendTick((id, frame) -> sent.add(id.getLeastSignificantBits() + frame));
        assertEquals(List.of("2b", "3start", "1start", "2c"), sent);
    }

    @Test
    void requestDuringReloadUsesLastPublicationAndFailureAbortsBothGenerations() {
        var queue = new TransferQueue<String>();
        queue.request(A, OLD, 0);
        queue.sendTick((id, frame) -> true);
        queue.request(B, OLD, 1); // reload event fired, publication still pending
        queue.resetRetries();
        queue.request(C, NEW, 2);
        var sent = new ArrayList<String>();
        queue.sendTick((id, frame) -> sent.add(id.getLeastSignificantBits() + frame));
        assertEquals(List.of("1d", "2start", "3start", "1done"), sent);
        assertEquals(2, queue.active());
        queue.clearTransfers();
        assertEquals(0, queue.active());
        queue.sendTick((id, frame) -> fail("stale frame"));
        queue.request(B, NEW, COOLDOWN);
        assertEquals(0, queue.active());
        queue.request(B, NEW, COOLDOWN + 1);
        sent.clear();
        queue.sendTick((id, frame) -> sent.add(frame));
        assertEquals(NEW, sent);
    }
}
