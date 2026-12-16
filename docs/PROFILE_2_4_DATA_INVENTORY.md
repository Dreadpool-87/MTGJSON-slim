# SQLite profile 2.4

Profile 2.4 retains all 224 columns, 8 tables, 20 lookup indexes, unique keys
and relationships of [profile 2.3](PROFILE_2_3_DATA_INVENTORY.md), and adds:

| Table | Added retained column | Upstream type |
| --- | --- | --- |
| `cards` | `printRunSize` | `INTEGER` |
| `tokens` | `printRunSize` | `INTEGER` |
| `sets` | `isUniversesBeyond` | `BOOLEAN` |

The total is 227 retained columns. No previously retained column is removed.
Existing omissions and printing/language selection remain unchanged. The exact
selection and source DDL are independently pinned in
[`contracts/main-profile-2.4.json`](../contracts/main-profile-2.4.json).
The previous profile and its lock remain available for historical reproduction.

The additions were observed in official `AllPrintings.sqlite.xz`, source
`5.3.0+20261201`, archive SHA-256
`2cfbd853582a42a1436bf4792c94d974fd5502e6cbc4f74bb54fbac5eec93fc6`.
The previous default rejected this source before conversion. The AllPrintings
JSON workflow was also blocked because it builds SQLite for its independent
same-source comparison before building JSON.

Column order may change in simple unconstrained upstream tables. Conversion
selects columns explicitly by name, and full projected source/output hashes
must still match. Added or removed fields, changed declared types, constraints,
duplicate field names, changed indexes and unknown schema objects remain blocking.
This is not automatic approval of future schema changes.

Profile 2.4 is historical. Scheduled SQLite and JSON comparison builds now use [profile 2.5](PROFILE_2_5_DATA_INVENTORY.md). The weekly schedules,
checksum checks, release decisions, `SKIP_UNCHANGED`, and publication guards are
unchanged. AtomicCards uses its existing independent `atomic-b1` contract.
