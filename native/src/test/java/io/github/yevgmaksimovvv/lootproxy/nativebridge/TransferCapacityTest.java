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
                new int[]{45, 1, 12}, new int[]{45, 5, 57}, new int[]{45, 10, 113},
                new int[]{344, 1, 86}, new int[]{344, 5, 430}, new int[]{344, 10, 860},
                new int[]{685, 1, 172}, new int[]{685, 5, 857}, new int[]{685, 10, 1713})) {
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
        var chunks = new ChunkSplitter(List.of(source), 24 * 1024, limit);
        assertEquals(683, chunks.count());
        assertEquals(limit, chunks.totalBytes());
        int[] offset = {0};
        chunks.forEach((index, chunk) -> {
            assertEquals(offset[0], index * 24 * 1024);
            assertTrue(chunk.length <= 24 * 1024);
            assertEquals(-1, Arrays.mismatch(source, offset[0], offset[0] + chunk.length,
                    chunk, 0, chunk.length));
            offset[0] += chunk.length;
        });
        assertEquals(limit, offset[0]);
        assertThrows(IllegalArgumentException.class,
                () -> new ChunkSplitter(List.of(source, new byte[1]), 24 * 1024, limit));
    }

    @Test
    void synchronizedThirtySecondRetriesCanPreventCompletionAtNearLimit() {
        var queue = new TransferQueue<Integer>();
        var frames = IntStream.range(0, 685).boxed().toList();
        var starts = new ArrayList<UUID>();
        for (int attempt = 0; attempt < 3; attempt++) {
            for (int i = 0; i < 5; i++) queue.request(id(i), frames, attempt * 600 * TICK_NANOS);
            int[] counts = new int[5];
            for (int tick = 0; tick < 600; tick++) {
                queue.sendTick((client, frame) -> {
                    int i = (int) client.getLeastSignificantBits();
                    assertEquals(counts[i]++, frame.intValue());
                    if (frame == 0) starts.add(client);
                    return true;
                });
            }
            assertArrayEquals(new int[]{480, 480, 480, 480, 480}, counts);
        }
        assertEquals(15, starts.size());
    }

    private static UUID id(int i) {
        return new UUID(0, i);
    }
}
