package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import org.junit.jupiter.api.Test;
import java.util.ArrayList;
import java.util.List;
import static org.junit.jupiter.api.Assertions.*;

class ChunkSplitterTest {
    private static List<byte[]> split(List<byte[]> input, int size, int limit) {
        var output = new ArrayList<byte[]>();
        new ChunkSplitter(input, size, limit).forEach((index, bytes) -> output.add(index, bytes.clone()));
        return output;
    }

    @Test
    void preservesBytesAcrossSourceBoundaries() {
        var output = split(List.of(new byte[]{1, 2, 3}, new byte[]{4, 5, 6}, new byte[]{7}), 4, 7);
        assertEquals(2, output.size());
        assertArrayEquals(new byte[]{1, 2, 3, 4}, output.get(0));
        assertArrayEquals(new byte[]{5, 6, 7}, output.get(1));
    }

    @Test
    void exactBoundaryAndEmptySourceChunks() {
        var output = split(List.of(new byte[0], new byte[]{1, 2}, new byte[0], new byte[]{3, 4}), 2, 4);
        assertEquals(2, output.size());
        assertArrayEquals(new byte[]{1, 2}, output.get(0));
        assertArrayEquals(new byte[]{3, 4}, output.get(1));
    }

    @Test
    void rejectsEmptyOversizedAndInvalidLimits() {
        assertThrows(IllegalArgumentException.class, () -> new ChunkSplitter(List.of(new byte[0]), 4, 10));
        assertThrows(IllegalArgumentException.class, () -> new ChunkSplitter(List.of(new byte[6], new byte[5]), 4, 10));
        assertThrows(IllegalArgumentException.class, () -> new ChunkSplitter(List.of(new byte[1]), 0, 10));
    }
}
