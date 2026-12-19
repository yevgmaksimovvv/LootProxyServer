package io.github.yevgmaksimovvv.lootproxy.agent;

import net.fabricmc.accesswidener.AccessWidener;
import net.fabricmc.accesswidener.AccessWidenerReader;
import net.fabricmc.accesswidener.AccessWidenerClassVisitor;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.ClassWriter;
import org.objectweb.asm.Opcodes;
import java.lang.instrument.*;
import java.security.ProtectionDomain;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Objects;

/** Applies upstream ALI/ACI access rules before Paper defines its NMS classes. */
public final class AccessAgent {
    public static void premain(String args, Instrumentation instrumentation) throws Exception {
        var widener = new AccessWidener();
        var reader = new AccessWidenerReader(widener);
        for (String resource : new String[]{"/ali.accesswidener", "/aci.accesswidener"}) {
            try (InputStream input = Objects.requireNonNull(AccessAgent.class.getResourceAsStream(resource), resource)) {
                reader.read(input.readAllBytes(), "official");
            }
        }
        var targets = widener.getTargets();
        for (Class<?> loaded : instrumentation.getAllLoadedClasses()) {
            if (targets.contains(loaded.getName())) {
                throw new IllegalStateException("ALI access target already loaded: " + loaded.getName());
            }
        }
        instrumentation.addTransformer(new ClassFileTransformer() {
            @Override
            public byte[] transform(ClassLoader loader, String name, Class<?> redef, ProtectionDomain domain, byte[] bytes) {
                if (name == null || !targets.contains(name.replace('/', '.'))) return null;
                try {
                    var source = new ClassReader(bytes);
                    var output = new ClassWriter(source, 0);
                    source.accept(AccessWidenerClassVisitor.createClassVisitor(Opcodes.ASM9, output, widener), 0);
                    return output.toByteArray();
                } catch (RuntimeException | LinkageError failure) {
                    System.setProperty("lootproxy.ali.access.failed", name);
                    System.err.println("LootProxyAccess could not widen " + name + ": " + failure);
                    return null;
                }
            }
        });
        try (var input = Objects.requireNonNull(AccessAgent.class.getResourceAsStream("/META-INF/lootproxy/agent.sha256"))) {
            System.setProperty("lootproxy.ali.access.fingerprint", new String(input.readAllBytes(), StandardCharsets.US_ASCII));
        }
        System.setProperty("lootproxy.ali.access.active", "true");
    }
}
