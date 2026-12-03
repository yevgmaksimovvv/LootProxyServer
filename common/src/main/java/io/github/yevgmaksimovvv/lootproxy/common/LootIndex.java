package io.github.yevgmaksimovvv.lootproxy.common;

import com.google.gson.*;
import java.util.*;
import java.util.function.Function;

public final class LootIndex {
    private static final int MAX_DEPTH = 32, MAX_STEPS = 100_000, MAX_OUTPUTS = 4096;
    private static final int MAX_PAGES=2048, MAX_TOTAL_OUTPUTS=32768, MAX_TOTAL_STEPS=500_000;
    public record Drop(String item, List<String> conditions) {
        public Drop { conditions = List.copyOf(conditions); }
    }
    public record Page(String table, List<Drop> drops) {
        public Page { drops = List.copyOf(drops); }
    }
    private LootIndex() {}

    public static List<Page> parse(String json, Function<String,List<String>> tags) {
        JsonObject tables = JsonParser.parseString(json).getAsJsonObject();
        var result = new ArrayList<Page>();
        int outputs=0,steps=0;
        for (var entry : tables.entrySet()) {
            String id = entry.getKey();
            int colon = id.indexOf(':');
            String path = colon < 0 ? id : id.substring(colon + 1);
            if (!(path.startsWith("entities/") || path.startsWith("entity/"))) continue;
            var scan = new Scan(tables, tags);
            scan.table(id, List.of(), new HashSet<>(), 0);
            outputs+=scan.drops.size();steps+=scan.steps;
            if(outputs>MAX_TOTAL_OUTPUTS || steps>MAX_TOTAL_STEPS || result.size()>=MAX_PAGES)
                throw new IllegalArgumentException("Loot index exceeds client limits");
            if (!scan.drops.isEmpty()) result.add(new Page(id, new ArrayList<>(scan.drops)));
        }
        return List.copyOf(result);
    }

    private static String string(JsonObject o, String k) {
        JsonElement e = o.get(k);
        return e != null && e.isJsonPrimitive() && e.getAsJsonPrimitive().isString() ? e.getAsString() : "";
    }
    private static List<String> notes(JsonObject o, List<String> inherited) {
        var list = new ArrayList<>(inherited);
        for (String key : List.of("condition","conditions","modifier","functions","weight","quality","rolls")) {
            if (o.has(key) && list.size()<16) {
                JsonElement value=o.get(key);
                if(key.equals("rolls") && value.isJsonPrimitive() && value.getAsJsonPrimitive().isNumber() && value.getAsDouble()==1.0) continue;
                String s = value.toString();
                list.add(key + ": " + (s.length() > 240 ? s.substring(0,240) + "…" : s));
            }
        }
        return List.copyOf(list);
    }
    private static final class Scan {
        final JsonObject tables;
        final Function<String,List<String>> tags;
        final Set<Drop> drops = new LinkedHashSet<>();
        int steps;
        Scan(JsonObject tables, Function<String,List<String>> tags) { this.tables = tables; this.tags = tags; }
        boolean stop(int depth) {
            if(depth>MAX_DEPTH || ++steps>MAX_STEPS || drops.size()>=MAX_OUTPUTS)
                throw new IllegalArgumentException("Loot table exceeds expansion limits");
            return false;
        }
        void table(String id, List<String> parent, Set<String> stack, int depth) {
            if (stop(depth) || !stack.add(id)) return;
            try { visitTable(tables.get(id), parent, stack, depth + 1); }
            finally { stack.remove(id); }
        }
        void visitTable(JsonElement e, List<String> parent, Set<String> stack, int depth) {
            if (stop(depth) || e == null || !e.isJsonObject()) return;
            JsonObject o = e.getAsJsonObject();
            List<String> n = notes(o,parent);
            if (o.has("pools") && o.get("pools").isJsonArray()) for (JsonElement p : o.getAsJsonArray("pools")) {
                if (!p.isJsonObject()) continue;
                JsonObject pool = p.getAsJsonObject();
                entries(pool.get("entries"),notes(pool,n),stack,depth+1);
            }
        }
        void entries(JsonElement e, List<String> parent, Set<String> stack, int depth) {
            if (stop(depth) || e == null || !e.isJsonArray()) return;
            for (JsonElement child : e.getAsJsonArray()) {
                if (stop(depth) || !child.isJsonObject()) continue;
                JsonObject o = child.getAsJsonObject();
                List<String> n = notes(o,parent);
                String type = string(o,"type").replace("minecraft:","");
                switch(type) {
                    case "item" -> add(string(o,"name"),n);
                    case "tag" -> {
                        String tag = string(o,"name");
                        if (tag.isEmpty()) tag = string(o,"items");
                        if (tag.startsWith("#")) tag = tag.substring(1);
                        if (!tag.isEmpty()) for (String item : tags.apply(tag)) add(item,n);
                        if (o.get("items") instanceof JsonArray arr) for (JsonElement v : arr) {
                            if (v.isJsonPrimitive() && v.getAsJsonPrimitive().isString()) {
                                String item = v.getAsString();
                                if (item.startsWith("#")) for (String tagged : tags.apply(item.substring(1))) add(tagged,n);
                                else add(item,n);
                            }
                        }
                    }
                    case "loot_table" -> {
                        JsonElement value = o.get("value");
                        if (value != null && value.isJsonObject()) visitTable(value,n,stack,depth+1);
                        else { String id = string(o,"value"); if (id.isEmpty()) id = string(o,"name"); if (!id.isEmpty()) table(id.contains(":")?id:"minecraft:"+id,n,stack,depth+1); }
                    }
                    case "alternatives","group","sequence" -> entries(o.get("children"),n,stack,depth+1);
                    default -> { /* Unknown or empty entry: do not invent a result. */ }
                }
            }
        }
        void add(String item,List<String> notes) {
            if (!item.isEmpty() && drops.size() < MAX_OUTPUTS) drops.add(new Drop(item.contains(":")?item:"minecraft:"+item,notes));
        }
    }
}
