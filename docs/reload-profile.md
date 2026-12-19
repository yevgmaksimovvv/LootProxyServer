# Datapack reload profile

The engineering target for this comparison was a maximum server tick of
**1,000 ms** across a reload, including publication. This deliberately
includes work outside the plugin. A one-second tick is already 20 nominal
ticks. This is a diagnostic target, not a deployment guarantee or a
calibrated certification budget. Any excess remains open for the
[capacity review](https://github.com/yevgmaksimovvv/LootProxyServer/issues/53)
and [controlled calibration](https://github.com/yevgmaksimovvv/LootProxyServer/issues/54).

## Experiment

Use disposable Paper 26.3 build 272 worlds with the same seed (42), flat
generation, view and simulation distances of 3, no players or recipe proxy,
JDK 25.0.1, `-Xms1g -Xmx3g -XX:ActiveProcessorCount=3 -Dlootproxy.benchmark=true`.
The local comparison used an arm64 Mac with 16 GiB RAM. Start a fresh JVM
for each row. Use the [integration tables](../scripts/integration_fixture.py)
alone and then with [1,536 chest tables, seed 10](../scripts/performance.py).
Use a test listener in both the control and treatment. Keep the plugin and
agent out of the control. Compare the bridge before and after pending-task
coalescing with the same timing instrumentation.

After startup, issue one warm-up and three successive `minecraft:reload`
commands from the server scheduler, allowing five end-of-tick observations
from each resource event before the next command. Then repeat once, invoking
the bridge's event handler twice more with the same event at MONITOR priority
before its scheduled task runs. Only this last case has injected duplicate
notifications. The control receives a fourth ordinary reload. The command
burst itself produced one event per command. There is no evidence that
Paper normally emits three notifications per reload.

Start each window immediately before dispatch. Take the maximum duration
from ServerTickEndEvent through the fifth observation. Sample used JVM heap
(total minus free) every 5 ms on a separate thread and again at tick end.
Record the difference in ThreadMXBean allocated bytes on the server thread
over the window. Allocations are cumulative and may greatly exceed retained
heap. Sampling can miss short peaks. No registry, player or world access
runs on the sampling thread.

## Observations

Each cell with two entries gives the worst of the three ordinary commands
followed by the final duplicate-notification test. Heap and allocation
columns are MiB. The warm-up tick is separate.

| Pack and bridge | Warm-up ms | Max tick ms | Sampled heap | Tick-end heap | Allocated |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordinary, absent | 367 | 234 / 175 | 1029 / 1090 | 1030 / 649 | 101 / 101 |
| Ordinary, before | 580 | 345 / 472 | 863 / 856 | 654 / 828 | 450 / 1137 |
| Ordinary, after | 601 | 471 / 547 | 863 / 854 | 661 / 736 | 452 / 448 |
| Expanded, absent | 484 | 286 / 227 | 1096 / 1101 | 1078 / 697 | 102 / 102 |
| Expanded, before | 1085 | 678 / 1598 | 1087 / 1029 | 583 / 371 | 1340 / 3805 |
| Expanded, after | 1667 | 842 / 681 | 1079 / 1056 | 632 / 422 | 1343 / 1337 |

With duplicate notifications on the expanded pack the bridge published
three times before the change and once after it. The ALI calls took
532, 430 and 356 ms before, and 425 ms after. For the single publication
the registry and supplemental resource work took 3.524 ms, frame encoding
0.230 ms and publication 0.030 ms. The next scheduler callback ran
0.094 ms after publication, compared with 220 ms on the ordinary pack
and 793 ms on the expanded pack after the first redundant publication
before the change. The callback indicates when the server could run more
work. A client still needs a fresh request and JEI indexing.

In a benchmark server log, correlate `PERF REBUILD` and `PERF NEXT_TICK`
by `publishedNs`. Durations ending in `Us` are microseconds. The wait
starts at the latest notification, with -1 for no notification. The
registry interval includes plugin setup, the ALI interval includes its
own compression, and encode covers wrapping the resulting data in ACI
frames. These monotonic timestamps are local to one JVM.

## Decision

Keep one pending rebuild, resolving the newest registry when it executes.
A later notification can schedule another rebuild even during execution.
Keep all Paper and ALI work on the server thread. Moving just the short
frame encoding step would not address the largest interval and would
require proving registry safety. The ordinary-pack duplicate tick and
several single reloads were slower in the second run. The data support
eliminating redundant work, with no reliable speedup for independent
reloads. The expanded warm-up **exceeded the target**. Repeat on the
intended hardware before any performance sign-off. The historical
[12.6-second tick](https://github.com/yevgmaksimovvv/LootProxyServer/actions/runs/49568179736/job/152627337949)
shared a machine with five client JVMs. The duplicate test cannot explain
that historical pause.
