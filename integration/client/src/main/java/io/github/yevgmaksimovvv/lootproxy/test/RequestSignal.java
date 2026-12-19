package io.github.yevgmaksimovvv.lootproxy.test;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.LongConsumer;

/** File signals for the isolated benchmark. Only paired requests hold the current render tick. */
final class RequestSignal {
    private RequestSignal() {}

    static boolean consume(Path request, long timeoutMs, LongConsumer armed)
            throws IOException, InterruptedException, TimeoutException {
        if (!Files.exists(request)) return false;
        long now = System.currentTimeMillis();
        String signal = Files.readString(request).strip();
        if (signal.startsWith("arm ")) {
            long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs);
            long token = positiveDecimal(signal.substring(4));
            Files.delete(request);
            armed.accept(token);

            // Returning to the render loop here could defer either send by several seconds.
            while (!Files.exists(request)) pause(deadline, 10);
            String release = Files.readString(request).strip();
            String prefix = "go " + token + " ";
            if (!release.startsWith(prefix)) throw new IllegalArgumentException("Unexpected paired release");
            long target = positiveDecimal(release.substring(prefix.length()));
            long delay = target - System.currentTimeMillis();
            if (delay <= 0) throw new IllegalArgumentException("Late paired release");
            do {
                pause(deadline, delay);
                delay = target - System.currentTimeMillis();
            } while (delay > 0);
            if (!Files.readString(request).strip().equals(release))
                throw new IllegalStateException("Paired release changed while waiting");
            checkDeadline(deadline);
        } else if (now < Long.parseLong(signal)) {
            return false;
        }
        Files.delete(request);
        return true;
    }

    private static long positiveDecimal(String value) {
        if (!value.matches("[1-9][0-9]*")) throw new IllegalArgumentException("Invalid paired signal");
        return Long.parseLong(value);
    }

    private static long checkDeadline(long deadline) throws TimeoutException {
        long remaining = deadline - System.nanoTime();
        if (remaining <= 0) throw new TimeoutException("Timed out waiting for paired release");
        return remaining;
    }

    private static void pause(long deadline, long millis) throws InterruptedException, TimeoutException {
        TimeUnit.NANOSECONDS.sleep(Math.min(checkDeadline(deadline), TimeUnit.MILLISECONDS.toNanos(millis)));
    }
}
