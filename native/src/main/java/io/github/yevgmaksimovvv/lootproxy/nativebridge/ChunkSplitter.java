package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import java.util.List;
import java.util.function.BiConsumer;

final class ChunkSplitter {
    private final List<byte[]> chunks;
    private final int size;
    private final int total;

    ChunkSplitter(List<byte[]> chunks, int size, int limit) {
        if (size <= 0 || limit <= 0) throw new IllegalArgumentException("Invalid chunk limits");

        long length = 0;
        for (byte[] chunk : chunks) {
            length += chunk.length;
            if (length > limit) throw new IllegalArgumentException("ALI snapshot exceeds " + limit + " bytes");
        }
        if (length == 0) throw new IllegalArgumentException("ALI generated an empty snapshot");
        this.chunks = chunks;
        this.size = size;
        this.total = (int) length;
    }

    int count() { return Math.ceilDiv(total, size); }
    int totalBytes() { return total; }

    /** The consumer must encode synchronously. Full chunks share a scratch array. */
    void forEach(BiConsumer<Integer, byte[]> encode) {
        int remaining = total;
        byte[] frame = new byte[Math.min(size, remaining)];
        int index = 0;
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
                    encode.accept(index++, frame);
                    if (remaining > 0 && remaining < size) frame = new byte[remaining];
                    offset = 0;
                }
            }
        }
    }
}
