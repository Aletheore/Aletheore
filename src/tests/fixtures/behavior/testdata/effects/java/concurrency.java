import java.util.concurrent.*;
class S { Band band;
  ExecutorService pool = Executors.newFixedThreadPool(4);  // effect: pool 4
  void f() throws Exception {
    pool.submit(() -> g());  // effect: spawn g
    Thread.sleep(500);  // effect: sleep 500
    band.submit(1);  // not an effect
  }
}
