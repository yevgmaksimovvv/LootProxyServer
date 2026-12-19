package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import org.junit.jupiter.api.Test;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class RebuildSchedulerTest {
    @Test
    void pendingNotificationsReadOnlyLatestDataAndLaterChangesStillRun() {
        var tasks = new ArrayDeque<Runnable>();
        var loaded = new ArrayList<Integer>();
        int[] registry = {0};
        var scheduler = new RebuildScheduler(tasks::add, () -> loaded.add(registry[0]));
        for (int generation = 1; generation <= 3; generation++) {
            registry[0] = generation;
            scheduler.request();
        }
        assertEquals(1, tasks.size());
        assertTrue(loaded.isEmpty());
        tasks.remove().run();
        registry[0]++;
        scheduler.request();
        tasks.remove().run();
        assertEquals(List.of(3, 4), loaded);
    }

    @Test
    void failedRebuildDoesNotBlockRecoveryOrNestedReload() {
        var tasks = new ArrayDeque<Runnable>();
        var scheduler = new RebuildScheduler[1];
        int[] calls = {0};
        scheduler[0] = new RebuildScheduler(tasks::add, () -> {
            if (++calls[0] == 1) throw new IllegalStateException();
            if (calls[0] == 2) scheduler[0].request();
        });
        scheduler[0].request();
        assertThrows(IllegalStateException.class, tasks.remove()::run);
        scheduler[0].request();
        tasks.remove().run();
        tasks.remove().run();
        assertEquals(3, calls[0]);
    }
}
