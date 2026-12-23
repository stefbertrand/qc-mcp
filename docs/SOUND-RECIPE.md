# A catalog-backed sound recipe

`qc_mcp.sound_recipe.glass_verse` resolves a controlled description into
model IDs, grid coordinates, catalog display units and typed wire values.
For example, the following phrase creates a declaration for a fixed wah
followed by a filtered echo.

```text
Glass verse. Fixed wah 35 %, echo high-pass 180 Hz, mix 22 %, feedback 28 %.
```

The numbers may vary within the installed catalog ranges. The compiler
requires an exact catalog model and parameter match. It reports an error for
input outside the documented syntax. This example specifies the high-pass
cutoff, mix and feedback of the echo. Tempo and note division are inherited
from the chosen device defaults.

The output has no destination, firmware-specific routing or hardware write
instructions. It can be consumed by a separate planner that validates an
empty destination and qualifies the placement and write order. The
declaration is a structural interpretation of the phrase. Listening and
judgment of the resulting sound require a separate check.
