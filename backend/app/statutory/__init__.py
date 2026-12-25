"""Indian statutory payroll (Phase 2): rule parameters and pure calculators.

Nothing here reads the database or the clock, and no legal rate is written in code: every rate,
ceiling, slab and limit arrives as parameters of an *approved, effective-dated rule version*
(``statutory_rule_sets``). The calculators are deterministic ``Decimal`` functions so a figure can
be reproduced from its inputs, and they are tested against official worked examples where an
official example was available (EPFO wage-ceiling FAQ, Sept 2026).
"""
