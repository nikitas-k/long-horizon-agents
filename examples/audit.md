# Audit log

| id | agent | type | declared | effective | review | G0 | G1 | G2 | G3 | G4 | G5 | G6 | notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| c1 | worker-a | number | VERIFIED | VERIFIED |  | pass | pass | pass | pass | - | - | - |  |
| c2 | worker-b | date | VERIFIED | UNVERIFIED | human | pass | pass | pass | pass | FAIL | FAIL | - | G4: 2026-11-05 not present in source; G5: conflicts on q3_call.date |
| c3 | worker-b | quote | VERIFIED | UNVERIFIED |  | pass | pass | FAIL | pass | - | - | - | G2: quote not found verbatim |
| c4 | orchestrator | fact | INFERENCE | UNVERIFIED |  | pass | - | - | - | - | - | FAIL | G6: basis not verified: ['c3'] |
| c5 | worker-a | fact | INFERENCE | UNVERIFIED |  | FAIL | - | - | - | - | - | - | G0: 'basis' is a required property |
| c6 | worker-a | attribution | VERIFIED | VERIFIED | human | pass | pass | pass | pass | - | - | - |  |
| c7 | worker-a | date | VERIFIED | VERIFIED | human | pass | pass | pass | pass | pass | pass | - |  |
| c8 | worker-b | fact | VERIFIED | UNVERIFIED |  | pass | FAIL | pass | pass | - | - | - | G1: snapshot only 37 bytes (failed fetch?) |
| c9 | worker-b | fact | VERIFIED | VERIFIED |  | pass | pass | pass | pass | - | - | - |  |
| c10 | orchestrator | fact | INFERENCE | INFERENCE |  | pass | - | - | - | - | - | pass |  |

## Conflicts

- `q3_call.date`: c2, c7 -> resolved by gates in favour of c7

Claims downgraded by gates: 5
