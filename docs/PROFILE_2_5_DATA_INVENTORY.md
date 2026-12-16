# SQLite profile 2.5

Profile 2.5 retains all 227 columns, 8 tables, 20 indexes, unique keys and
relationships of [profile 2.4](PROFILE_2_4_DATA_INVENTORY.md). It adds
`cards.gameChangerCategory` (`TEXT`, nullable), for 228 retained columns.
The corresponding optional AtomicCards string is also retained. AllPrintings
JSON already retains the field under its existing policy.

The exact selection and source schema are pinned in
[`contracts/main-profile-2.5.json`](../contracts/main-profile-2.5.json).
Only this reviewed addition is approved: unrelated field, type, constraint
and index changes remain blocking. No publishing or schedule rules change.
The profiles and contracts used by older SQLite releases are unchanged.
