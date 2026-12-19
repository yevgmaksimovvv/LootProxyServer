package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import java.util.function.Consumer;

/** Server thread only. Resolve the current registries when the queued task runs. */
final class RebuildScheduler {
    private final Consumer<Runnable> schedule;
    private final Runnable rebuild;
    private boolean pending;

    RebuildScheduler(Consumer<Runnable> schedule, Runnable rebuild) {
        this.schedule = schedule;
        this.rebuild = rebuild;
    }

    void request() {
        if (pending) return;
        schedule.accept(() -> {
            pending = false;
            rebuild.run();
        });
        pending = true;
    }
}
