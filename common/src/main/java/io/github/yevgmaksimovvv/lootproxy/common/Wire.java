package io.github.yevgmaksimovvv.lootproxy.common;

import java.io.*;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.zip.*;

public final class Wire {
    public static final String REQUEST = "lootproxy:request_v1", CHUNK = "lootproxy:chunk_v1";
    public static final int CHUNK_BYTES = 24 * 1024, MAX_COMPRESSED = 4 * 1024 * 1024, MAX_RAW = 32 * 1024 * 1024;
    public static final int MAX_CHUNKS = (MAX_COMPRESSED + CHUNK_BYTES - 1) / CHUNK_BYTES;
    private Wire() {}

    public static List<byte[]> encode(String json) throws IOException {
        byte[] raw = json.getBytes(StandardCharsets.UTF_8);
        if (raw.length > MAX_RAW) throw new IOException("Loot snapshot too large");
        var out = new ByteArrayOutputStream();
        try (var zip = new GZIPOutputStream(out)) { zip.write(raw); }
        byte[] compressed = out.toByteArray();
        if (compressed.length > MAX_COMPRESSED) throw new IOException("Compressed snapshot too large");
        int total = (compressed.length + CHUNK_BYTES - 1) / CHUNK_BYTES;
        var frames = new ArrayList<byte[]>(total);
        for (int i = 0; i < total; i++) {
            int from = i * CHUNK_BYTES, len = Math.min(CHUNK_BYTES, compressed.length - from);
            frames.add(ByteBuffer.allocate(8 + len).putInt(total).putInt(i).put(compressed, from, len).array());
        }
        return List.copyOf(frames);
    }

    public static String decode(byte[] compressed) throws IOException {
        if (compressed.length > MAX_COMPRESSED) throw new IOException("Compressed snapshot too large");
        try (var zip = new GZIPInputStream(new ByteArrayInputStream(compressed))) {
            byte[] raw = zip.readNBytes(MAX_RAW + 1);
            if (raw.length > MAX_RAW) throw new IOException("Expanded snapshot too large");
            return new String(raw, StandardCharsets.UTF_8);
        }
    }

    // One ordered transfer per connection; reject duplicates, gaps and oversized frames.
    public static final class Receiver {
        private ByteArrayOutputStream data;
        private int total, next;
        public void reset() { data = null; total = next = 0; }
        public Optional<byte[]> accept(byte[] frame) throws IOException {
            try {
                if (frame.length < 9 || frame.length > CHUNK_BYTES + 8) throw new IOException("Bad frame length");
                ByteBuffer buf = ByteBuffer.wrap(frame);
                int count = buf.getInt(), index = buf.getInt();
                if (count < 1 || count > MAX_CHUNKS || index < 0 || index >= count) throw new IOException("Bad frame index");
                if (index == 0) { if (data != null) throw new IOException("Overlapping transfers"); data = new ByteArrayOutputStream(); total = count; next = 0; }
                if (data == null || count != total || index != next || data.size() + buf.remaining() > MAX_COMPRESSED) throw new IOException("Invalid transfer sequence");
                if (index < count - 1 && buf.remaining() != CHUNK_BYTES) throw new IOException("Short non-final frame");
                data.write(frame, 8, frame.length - 8);
                next++;
                if (next != total) return Optional.empty();
                byte[] result = data.toByteArray();
                reset();
                return Optional.of(result);
            } catch (IOException e) { reset(); throw e; }
        }
    }
}
