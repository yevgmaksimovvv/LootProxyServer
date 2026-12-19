import java.lang.classfile.ClassFile;
import java.lang.classfile.ClassTransform;
import java.lang.classfile.Opcode;
import java.lang.classfile.instruction.FieldInstruction;
import java.lang.constant.ClassDesc;
import java.lang.constant.MethodTypeDesc;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.HexFormat;

/**
 * Paper 272 changes both private ItemEnchantments descriptors. Redirect only ALI's field
 * read to the public API, leaving its comparator, entry mapper and ACI encoding intact.
 * Remove this build step when the pinned upstream handler uses the public API itself.
 * https://github.com/yanny7/AdvancedLootInfo/blob/c8818b43eb006f68c342e40096ff1efa3e120fd9/ali/common/src/main/java/com/yanny/ali/plugin/server/DataComponentTooltipUtils.java#L83
 */
final class AdaptEnchantmentTooltip {
    public static void main(String[] args) throws Exception {
        byte[] source = Files.readAllBytes(Path.of(args[0]));
        String digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(source));
        if (!digest.equals("b52b5bbf3374bd2d847a57c07f407b4db32d2ff85467e291d78c2cf2470656a9")) {
            throw new IllegalStateException("ALI DataComponentTooltipUtils changed. Review the Paper adaptation.");
        }

        var format = ClassFile.of(ClassFile.ConstantPoolSharingOption.NEW_POOL);
        var original = format.parse(Path.of(args[1]));
        var owner = ClassDesc.of("net.minecraft.world.item.enchantment.ItemEnchantments");
        var helper = ClassDesc.of("io.github.yevgmaksimovvv.lootproxy.nativebridge.EnchantmentEntries");
        int[] reads = {0};
        var patched = format.transformClass(original, ClassTransform.transformingMethodBodies(
                method -> method.methodName().equalsString("getItemEnchantmentsTooltip"),
                (code, element) -> {
                    if (element instanceof FieldInstruction field && field.opcode() == Opcode.GETFIELD
                            && field.owner().asSymbol().equals(owner) && field.name().equalsString("enchantments")
                            && field.type().equalsString("Lit/unimi/dsi/fastutil/objects/Object2IntOpenHashMap;")) {
                        reads[0]++;
                        code.invokestatic(helper, "asMap", MethodTypeDesc.of(ClassDesc.of("java.util.Map"), owner));
                    } else {
                        code.with(element);
                    }
                }));
        if (reads[0] != 1) throw new IllegalStateException("Expected one ALI enchantment field read, found " + reads[0]);
        Path output = Path.of(args[2]);
        Files.createDirectories(output.getParent());
        Files.write(output, patched);
    }
}
