package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import org.junit.jupiter.api.Test;
import java.util.List;
import static org.junit.jupiter.api.Assertions.*;

class ChunkSplitterTest {
    @Test
    void preservesBytesAcrossSourceBoundaries() {
        var output = ChunkSplitter.split(List.of(new byte[]{1, 2, 3}, new byte[]{4, 5, 6}, new byte[]{7}), 4, 7);
        assertEquals(2, output.size());
        assertArrayEquals(new byte[]{1, 2, 3, 4}, output.get(0));
        assertArrayEquals(new byte[]{5, 6, 7}, output.get(1));
        assertEquals(7, output.stream().mapToInt(chunk -> chunk.length).sum());
    }

    @Test
    void exactBoundaryAndEmptySourceChunks() {
        var output = ChunkSplitter.split(List.of(new byte[0], new byte[]{1, 2}, new byte[0], new byte[]{3, 4}), 2, 4);
        assertEquals(2, output.size());
        assertArrayEquals(new byte[]{1, 2}, output.get(0));
        assertArrayEquals(new byte[]{3, 4}, output.get(1));
        assertEquals(4, output.stream().mapToInt(chunk -> chunk.length).sum());
    }

    @Test
    void rejectsEmptyOversizedAndInvalidLimits() {
        assertThrows(IllegalArgumentException.class, () -> ChunkSplitter.split(List.of(new byte[0]), 4, 10));
        assertThrows(IllegalArgumentException.class, () -> ChunkSplitter.split(List.of(new byte[6], new byte[5]), 4, 10));
        assertThrows(IllegalArgumentException.class, () -> ChunkSplitter.split(List.of(new byte[1]), 0, 10));
    }
}
// Repeat the unchanged ordinary checks with the reviewed snapshot checksum aliases.
