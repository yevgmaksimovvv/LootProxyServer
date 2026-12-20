package io.github.yevgmaksimovvv.lootproxy.nativebridge;

import net.minecraft.world.level.storage.loot.LootTable;

import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Proxy;
import java.net.URL;
import java.net.URLClassLoader;
import java.nio.file.Path;
import java.util.concurrent.atomic.AtomicReference;

/** Runs each failure in a fresh JVM against the shaded agent and its own access rules. */
public final class AgentFailureCheck {
    private static final String PREFIX = "lootproxy.ali.access.";

    public static void main(String[] args) throws Exception {
        boolean preloaded = switch (args[0]) {
            case "Preloaded" -> true;
            case "Transformer" -> false;
            default -> throw new IllegalArgumentException(args[0]);
        };
        var registered = new AtomicReference<ClassFileTransformer>();
        var instrumentation = (Instrumentation) Proxy.newProxyInstance(Instrumentation.class.getClassLoader(),
                new Class<?>[]{Instrumentation.class}, (proxy, method, params) -> switch (method.getName()) {
                    case "getAllLoadedClasses" -> preloaded ? new Class<?>[]{LootTable.class} : new Class<?>[0];
                    case "addTransformer" -> {
                        if (!registered.compareAndSet(null, (ClassFileTransformer) params[0])) {
                            throw new AssertionError("Multiple transformers registered");
                        }
                        yield null;
                    }
                    default -> throw new AssertionError(method);
                });
        URL jar = Path.of(args[1]).toUri().toURL();
        try (var loader = new URLClassLoader(new URL[]{jar}, ClassLoader.getPlatformClassLoader())) {
            var premain = loader.loadClass("io.github.yevgmaksimovvv.lootproxy.agent.AccessAgent")
                    .getMethod("premain", String.class, Instrumentation.class);
            try {
                premain.invoke(null, null, instrumentation);
            } catch (InvocationTargetException error) {
                if (!preloaded || !(error.getCause() instanceof IllegalStateException failure)
                        || !failure.getMessage().contains(LootTable.class.getName())) {
                    throw error;
                }
                if (registered.get() != null || System.getProperty(PREFIX + "active") != null
                        || System.getProperty(PREFIX + "fingerprint") != null) {
                    throw new AssertionError("Agent registered after rejecting an already loaded target");
                }
                return;
            }
            if (preloaded) throw new AssertionError("Accepted an already loaded target");
            checkTransformer(registered.get());
        }
    }

    private static void checkTransformer(ClassFileTransformer transformer) throws Exception {
        String expected = System.getProperty(PREFIX + "fingerprint", "");
        var flags = System.getProperties();
        byte[] invalid = new byte[0];
        if (transformer == null || transformer.transform(null, "unrelated/Type", null, null, invalid) != null
                || ServerCompatibility.problem("26.3", expected, flags) != null) {
            throw new AssertionError("Expected a healthy agent before the malformed target");
        }
        String target = LootTable.class.getName().replace('.', '/');
        if (transformer.transform(null, target, null, null, invalid) != null
                || !target.equals(System.getProperty(PREFIX + "failed"))
                || !"LootProxyAccess transformation failed.".equals(ServerCompatibility.problem("26.3", expected, flags))) {
            throw new AssertionError("Malformed target did not stop bridge startup");
        }
    }
}
