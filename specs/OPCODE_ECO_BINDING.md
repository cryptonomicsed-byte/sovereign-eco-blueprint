# Opcode → ecosystem binding: proposals, not proof of live integration

This file describes only the OSOVM `main` snapshot `7f26613932f27319fc9241dab20cf8d116ab7143` and the local Techgnosis v2 compiler checkout `d4dca5ba10ee92cee57f76db774acb3b1b38d665`. To refresh, run `python3 specs/opcode_spec_check.py` (online) and update the pin if it reports remote movement. No Vantage, Sui, or other cross-repo surface was executed or audited in this pass.

| Dimension | Count | Meaning |
|---|---:|---|
| OSOVM generated spec | 173 bytes / 181 names | Eight `0xa0`–`0xa7` names are aliases, not extra instructions. The remote byte probe classified 168 as dispatched and five as unimplemented. |
| `OPCODE_SPEC.toml` `proposed_surface` | 71 | Earlier blueprint's *unaudited candidates*: `surface`/`repo` fields are suggestions, **not** verified calls or functioning Move contracts. |
| `unbound` | 97 | Dispatch exists in OSOVM, but no external binding was verified here; includes the five new GlyphIndex bytes `0xf0`–`0xf4`. |
| `unimplemented` | 5 | CALL, DELEGATE, CREATE, SELFDESTRUCT, VEIL_GRANT. OSOVM marks these fail-closed/offloaded, not implemented. |
| Techgnosis v2 compiler binds | 5 | `biponSeed`→BIPON_SEED, `tithe`→TITHE, `nonreentrant`→NONREENTRANT, `genesisFlawToken`→GENESIS_FLAW_TOKEN, `veil`→VEIL. It binds *names* to generated OSOVM bytes. |
| Other Techgnosis legacy attributes | 20 unbound, 2 rejected | The 20 `target_byte` values in `TECHGNOSIS_OPCODES.toml` are **proposals only**. `@impact` was removed as a caller-priced mint; `@sabbath` is a runtime precondition, not an instruction. |

**False-dispatcher correction.** The first pass used OSOVM's 27-handler `vm_core.jl` and claimed only 27/168 dispatch. The served dispatcher is `src/oso_vm.jl`; on pinned remote `main`, the other file is named `src/vm_core.UNWIRED.jl`. The earlier 13-byte “missing” list included the eight `0xa0`–`0xa7` ORISA/universal alias bytes. Those bytes really dispatch by helper dictionary/range. The remaining five missing bytes are still blockers for a general-purpose contract language. Do not treat the inventory's 168 dispatches as 168 proven end-to-end integrations.

**Execution boundary.** Techgnosis's v2 compiler is fail-closed on *unbound attributes*, but its separate legacy VM still interprets bytes using its old meanings. Point v2 IR only at a compatible OSOVM endpoint after testing with a working Julia runtime; byte inventory alone does not prove that a program is safe to run. `@birth` expands to OSOVM names including a block-0 genesis token mint; `@think` and `@act` are deliberately blocked until HERMETIC_GATE and CAPABILITY_CHECK exist. Do not label the entire Techgnosis language “production-ready” based on five compilable attributes.

**Next audit before promoting a proposal.** Trace the real caller, the served VM branch, and the actual domain route/contract; run both OSOVM's byte probe (`tools/opcode_spec.py check`) and Techgnosis's `test/compiler_spec_test.jl` with Julia. For stateful/financial actions also test authorization, state persistence, rejected inputs and settlement. Promote `proposed_surface` only after a behavioral, not textual, cross-repo proof.
