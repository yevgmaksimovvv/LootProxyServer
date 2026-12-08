package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.UUID;
import java.util.stream.IntStream;

import static org.junit.jupiter.api.Assertions.*;

class TransferCapacityTest {
    private static final long TICK_NANOS = 50_000_000L;

    @Test
    void sharedBudgetAndRoundRobinAtRepresentativeSizes() {
        // Independent expected chunk/frame and tick counts (24 KiB data, two control frames).
        for (int[] scenario : List.of(
                new int[]{45, 1, 12}, new int[]{45, 2, 23}, new int[]{45, 5, 57}, new int[]{45, 10, 113},
                new int[]{344, 1, 86}, new int[]{344, 2, 172}, new int[]{344, 5, 430}, new int[]{344, 10, 860},
                new int[]{685, 1, 172}, new int[]{685, 2, 343}, new int[]{685, 5, 857}, new int[]{685, 10, 1713})) {
            int frames = scenario[0], clients = scenario[1], ticks = scenario[2];
            var queue = new TransferQueue<Integer>();
            var shared = IntStream.range(0, frames).boxed().toList();
            int[] received = new int[clients];
            int[] completed = new int[clients];
            for (int i = 0; i < clients; i++) queue.request(id(i), shared, 0);
            for (int tick = 1; tick <= ticks; tick++) {
                int current = tick;
                int[] sent = {0};
                queue.sendTick((client, frame) -> {
                    int i = (int) client.getLeastSignificantBits();
                    assertEquals(received[i]++, frame.intValue(), "frame order");
                    if (received[i] == frames) completed[i] = current;
                    sent[0]++;
                    return true;
                });
                assertEquals(Math.min(4, frames * clients - (tick - 1) * 4), sent[0]);
                assertTrue(Arrays.stream(received).max().orElseThrow()
                        - Arrays.stream(received).min().orElseThrow() <= 1, "round-robin fairness");
            }
            assertTrue(Arrays.stream(received).allMatch(n -> n == frames));
            assertEquals(ticks, Arrays.stream(completed).max().orElseThrow());
            if (frames == 685 && clients == 2)
                assertTrue(ticks < 600, "Two near-limit clients must finish before the upstream 30-second deadline");
            queue.sendTick((client, frame) -> fail("unexpected extra frame"));
            System.out.printf("CAPACITY frames=%d clients=%d ticks=%d completion=%s%n",
                    frames, clients, ticks, Arrays.toString(completed));
        }
    }

    @Test
    void nearLimitSplitPreservesBytesAndRejectsOneExtraByte() {
        int limit = 16 * 1024 * 1024;
        byte[] source = new byte[limit];
        for (int i = 0; i < source.length; i++) {
            source[i] = (byte) (i ^ (i >>> 8) ^ (i >>> 16));
        }
        var chunks = ChunkSplitter.split(List.of(source), 24 * 1024, limit);
        assertEquals(683, chunks.size());
        int offset = 0;
        for (byte[] chunk : chunks) {
            assertTrue(chunk.length <= 24 * 1024);
            assertEquals(-1, Arrays.mismatch(source, offset, offset + chunk.length,
                    chunk, 0, chunk.length));
            offset += chunk.length;
        }
        assertEquals(limit, offset);
        assertThrows(IllegalArgumentException.class,
                () -> ChunkSplitter.split(List.of(source, new byte[1]), 24 * 1024, limit));
    }

    @Test
    void synchronizedThirtySecondRetriesCanPreventCompletionAtNearLimit() {
        var frames = IntStream.range(0, 685).boxed().toList();
        for (int clients : List.of(5, 10)) {
            var queue = new TransferQueue<Integer>();
            var starts = new ArrayList<UUID>();
            int expectedPerAttempt = 2400 / clients;
            for (int attempt = 0; attempt < 3; attempt++) {
                for (int i = 0; i < clients; i++)
                    queue.request(id(i), frames, attempt * 600 * TICK_NANOS);
                int[] counts = new int[clients];
                for (int tick = 0; tick < 600; tick++) {
                    queue.sendTick((client, frame) -> {
                        int i = (int) client.getLeastSignificantBits();
                        assertEquals(counts[i]++, frame.intValue());
                        if (frame == 0) starts.add(client);
                        return true;
                    });
                }
                assertArrayEquals(IntStream.range(0, clients).map(i -> expectedPerAttempt).toArray(), counts);
            }
            assertEquals(clients * 3, starts.size());
        }
    }

    private static UUID id(int i) {
        return new UUID(0, i);
    }
}
