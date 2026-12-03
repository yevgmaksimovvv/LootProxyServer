package io.github.yevgmaksimovvv.lootproxy.common;
import org.junit.jupiter.api.Test;
import java.util.*;
import java.io.IOException;
import static org.junit.jupiter.api.Assertions.*;
class WireTest {
 @Test void roundTrip() throws Exception {
   byte[] random=new byte[150000];new Random(7).nextBytes(random);
   String input=Base64.getEncoder().encodeToString(random);
   var frames=Wire.encode(input);assertTrue(frames.size()>1);
   var r=new Wire.Receiver();byte[] done=null;
   for(var f:frames){var out=r.accept(f);if(out.isPresent())done=out.get();}
   assertNotNull(done);assertEquals(input,Wire.decode(done));
 }
 @Test void rejectsGapAndOversize() throws Exception {
   byte[] data=new byte[90000];new Random(1).nextBytes(data);
   var f=Wire.encode(Base64.getEncoder().encodeToString(data));
   var r=new Wire.Receiver();
   assertThrows(IOException.class,()->r.accept(f.get(1)));
   assertThrows(IOException.class,()->r.accept(new byte[Wire.CHUNK_BYTES+9]));
   assertTrue(r.accept(f.get(0)).isEmpty());
   assertThrows(IOException.class,()->r.accept(f.get(0)));
 }
}
