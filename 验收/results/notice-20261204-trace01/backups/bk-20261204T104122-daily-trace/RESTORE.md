# 恢复（不要覆盖生产）

备份：`bk-20261204T104122-daily-trace`　tier=daily　keep_days=7

```powershell
python ops/restore.py --backup C:/Users/ASUS/Desktop/agent开发项目/验收/results/notice-20261204-trace01/backups/bk-20261204T104122-daily-trace --target _wp11_ops/drill/restore-manual --delete-target
```

`restore.py` 只往 `--target` 写，断言：逐文件 sha256 == manifest、SQLite `quick_check=ok`、逐表行数 == manifest、审计链 `verify_chain()` True，并记录 RTO。
