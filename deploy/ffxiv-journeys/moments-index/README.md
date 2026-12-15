# FFXIV Recent Moments index

Load the revised workspace and schema-readiness code before applying the
generated column and index. The revised query supports both schema versions. Both additive statements require online DDL with
`LOCK=NONE`. Confirm sufficient index space and the live query plan
before switching source. If the index build fails after the generated
column is added, retain the existing application and remove the unused
column once the migration operator confirms the index is absent.

For rollback, remove the index and generated column while the compatible
source is still running. Then restore the previous workspace and schema
source and their continuity pins. This preserves
every underlying receipt.

Run the disposable MariaDB regression from a Server A checkout:

```bash
bash deploy/bin/questlog-stage -- bash deploy/ffxiv-journeys/moments-index/rehearse.sh
```
