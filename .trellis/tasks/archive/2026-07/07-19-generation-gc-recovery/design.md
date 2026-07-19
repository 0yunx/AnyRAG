# Design

Add repository methods for GC lease acquire/renew/release, due-job claim, retention checks, and
success/failure updates. Delete through the async vector protocol; pointer checks happen in the
SQL claim transaction. Lifespan workers are bounded and cancellation-aware.
