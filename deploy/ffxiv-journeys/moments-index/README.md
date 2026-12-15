# FFXIV Recent Moments index

Install the generated column and index before loading the revised
workspace code. Both additive statements require online DDL with
`LOCK=NONE`. Confirm sufficient index space and the live query plan
before switching source. If the index build fails after the generated
column is added, retain the existing application and remove the unused
column once the migration operator confirms the index is absent.

Rollback starts by restoring the previous workspace source and its
continuity pin. After the previous source is running, use the inverse
migration to remove the index and generated column. This preserves
every underlying receipt.

Run the disposable MariaDB regression from a Server A checkout:

```bash
bash deploy/bin/questlog-stage -- bash deploy/ffxiv-journeys/moments-index/rehearse.sh
```
