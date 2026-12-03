package io.github.yevgmaksimovvv.lootproxy.common;
import org.junit.jupiter.api.Test;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
class LootIndexTest {
 @Test void resolvesNestedAndConditionalDrops(){
   String json="""
     {"minecraft:entities/zombie":{"pools":[{"condition":{"type":"minecraft:random_chance","chance":0.04},"entries":[{"type":"minecraft:loot_table","value":"minecraft:archaeology/ruins"}]},{"entries":[{"type":"minecraft:item","name":"minecraft:rotten_flesh"}]}]},
      "minecraft:archaeology/ruins":{"pools":[{"entries":[{"type":"minecraft:item","name":"minecraft:diamond"},{"type":"minecraft:tag","items":"#minecraft:test"},{"type":"minecraft:loot_table","value":"minecraft:entities/zombie"}]}]}}
     """;
   var pages=LootIndex.parse(json,t->List.of("minecraft:emerald"));
   assertEquals(1,pages.size());
   var drops=pages.getFirst().drops();
   assertEquals(Set.of("minecraft:diamond","minecraft:emerald","minecraft:rotten_flesh"),new HashSet<>(drops.stream().map(LootIndex.Drop::item).toList()));
   assertTrue(drops.stream().filter(d->d.item().equals("minecraft:diamond")).findFirst().orElseThrow().conditions().stream().anyMatch(s->s.contains("0.04")));
 }
 @Test void ignoresUnknownAndEmptyEntries(){
   assertTrue(LootIndex.parse("{\"minecraft:entities/pig\":{\"pools\":[{\"entries\":[{\"type\":\"minecraft:empty\"}]}]}}",t->List.of()).isEmpty());
 }
}
