"""qbot's database migrations: one `.sql` file each, applied in file-name order on start.

Name a file `NNNN_<area>_<what>.sql`, taking the next number after the highest on the integration
branch. Two branches picking the same number is fine: a migration is known by its whole file name,
and one that sorts before others already applied still runs. Never edit or rename a migration once
it has merged (qbot refuses to start if one changed); add a new one instead. Don't write BEGIN or
COMMIT: each file runs in its own transaction.
"""
