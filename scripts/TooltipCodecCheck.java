import com.yanny.aci.api.ICoreServerUtils;
import com.yanny.aci.api.NumberExpr;
import com.yanny.aci.tooltip.TooltipNode;
import com.yanny.aci.tooltip.TooltipNodePalette;
import com.yanny.aci.tooltip.TooltipNumber;
import io.netty.buffer.Unpooled;
import net.minecraft.core.RegistryAccess;
import net.minecraft.network.RegistryFriendlyByteBuf;

import java.lang.reflect.Proxy;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.List;

/** Separate JVMs exchange only bytes. No production protocol or classpath changes. */
public final class TooltipCodecCheck {
    private static final int TRAILER = 0x11223344;
    private static final short FLAGS = TooltipNode.FLAG_NUMBER | TooltipNode.FLAG_HAS_VALUE;

    public static void main(String[] args) throws Exception {
        for (Class<?> type : List.of(TooltipNumber.class, NumberExpr.class, TooltipNode.class)) {
            var origin = Path.of(type.getProtectionDomain().getCodeSource().getLocation().toURI());
            if (!Files.isSameFile(origin, Path.of(args[1]))) throw new AssertionError(origin);
        }
        var number = new TooltipNumber(NumberExpr.constant(0.25), true, null);
        var small = Path.of("number.bin");
        var nested = Path.of("nested.bin");
        if (args[0].equals("encode")) {
            var buf = buffer(new byte[0]);
            number.encode(buf);
            if (buf.readableBytes() != 11) throw new AssertionError("Unexpected number width");
            Files.write(small, bytes(buf));
            var palette = new TooltipNodePalette("ali");
            var child = TooltipNode.getOrCreate(palette, null, new String[]{"child"}, null,
                    number, null, FLAGS, List.of());
            TooltipNode.getOrCreate(palette, null, new String[]{"parent"}, null,
                    number, null, FLAGS, List.of(child));
            var utils = (ICoreServerUtils<?>) Proxy.newProxyInstance(ICoreServerUtils.class.getClassLoader(),
                    new Class<?>[]{ICoreServerUtils.class}, (proxy, method, params) -> {
                        if (method.getName().equals("getTooltipCache")) return palette;
                        throw new AssertionError(method);
                    });
            palette.encode(utils, buf);
            buf.writeInt(TRAILER);
            Files.write(nested, bytes(buf));
        } else {
            var buf = buffer(Files.readAllBytes(small));
            if (!number.equals(TooltipNumber.decode(buf)) || buf.isReadable()) throw new AssertionError("Number");
            // Controlled incompatible layout with a trailing tabulated flag.
            try {
                buf.readBoolean();
                throw new AssertionError("Byte 12 should be absent");
            } catch (IndexOutOfBoundsException expected) {
                buf.resetReaderIndex();
            }
            buf.writeBoolean(true);
            if (!number.equals(TooltipNumber.decode(buf)) || buf.readableBytes() != 1 || !buf.readBoolean()) {
                throw new AssertionError("Expected one unread flag");
            }
            buf = buffer(Files.readAllBytes(nested));
            if (buf.readVarInt() != 2) throw new AssertionError("Palette size");
            for (String value : List.of("child", "parent")) {
                var node = TooltipNode.decodeRaw(null, buf); // Unindexed values do not need a resolver.
                if (!number.equals(node.number()) || node.flags() != FLAGS
                        || !Arrays.equals(new String[]{value}, node.values())
                        || !node.children().equals(value.equals("child") ? List.of() : List.of(0))) {
                    throw new AssertionError(node);
                }
            }
            if (buf.readInt() != TRAILER || buf.isReadable()) throw new AssertionError("Trailer");
            System.out.println("PASS: number 11 bytes, nested palette and trailer, 0 unread; flag mismatch 11/12");
        }
        System.out.println(args[0] + " via " + Path.of(args[1]).getFileName());
    }

    private static RegistryFriendlyByteBuf buffer(byte[] data) {
        return new RegistryFriendlyByteBuf(Unpooled.buffer().writeBytes(data), RegistryAccess.EMPTY);
    }

    private static byte[] bytes(RegistryFriendlyByteBuf buf) {
        byte[] bytes = new byte[buf.readableBytes()];
        buf.readBytes(bytes);
        return bytes;
    }
}
