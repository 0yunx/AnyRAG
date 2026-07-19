# Design

Use injectable repository/vector seams rather than global monkeypatches. Parameterize failure
points and assert SQL state, pointer visibility, and physical calls after restart. Use pytest
markers and explicit environment gates for live tests.
