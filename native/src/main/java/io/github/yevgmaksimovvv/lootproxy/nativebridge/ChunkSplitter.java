package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import java.util.ArrayList;
import java.util.List;

final class ChunkSplitter {
    private ChunkSplitter() {}

    static List<byte[]> split(List<byte[]> chunks, int size, int limit) {
        if (size <= 0 || limit <= 0) throw new IllegalArgumentException("Invalid chunk limits");

        long total = 0;
        for (byte[] chunk : chunks) {
            total += chunk.length;
            if (total > limit) throw new IllegalArgumentException("ALI snapshot exceeds " + limit + " bytes");
        }
        if (total == 0) throw new IllegalArgumentException("ALI generated an empty snapshot");

        int remaining = (int) total;
        var result = new ArrayList<byte[]>((remaining - 1) / size + 1);
        byte[] frame = new byte[Math.min(size, remaining)];
        int offset = 0;
        for (byte[] chunk : chunks) {
            int read = 0;
            while (read < chunk.length) {
                int count = Math.min(chunk.length - read, frame.length - offset);
                System.arraycopy(chunk, read, frame, offset, count);
                read += count;
                offset += count;
                remaining -= count;
                if (offset == frame.length) {
                    result.add(frame);
                    if (remaining > 0) frame = new byte[Math.min(size, remaining)];
                    offset = 0;
                }
            }
        }
        return result;
    }
}
