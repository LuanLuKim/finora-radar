# Contracts changelog

- P0: Initial MVP contracts; see the P0 Result note for zone bindings and trace semantics.
- P0: Existing signatures unchanged. `agents.pii` masks nested person fields and repeated values from them;
  `agents.runner` retains sanitized tool descriptions rather than masking them as record free text.
- P1 review: trace amounts are null when source coverage is partial; known zero remains zero. C06 adds
  current financial projections to historical workflow bindings; C02 publishes dated `OutcomeVerified`
  events only when the previous release and exact obligation evidence support closure.
