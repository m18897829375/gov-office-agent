# 恢复（不要覆盖生产）

备份：`bk-20261130T231258-daily-drill`　tier=daily　keep_days=7

```powershell
python ops/restore.py --backup C:/Users/ASUS/Desktop/agent开发项目/harness-v1/_wp11_ops/backups/bk-20261130T231258-daily-drill --target _wp11_ops/drill/restore-manual --delete-target
```

`restore.py` 只往 `--target` 写，断言：逐文件 sha256 == manifest、SQLite `quick_check=ok`、逐表行数 == manifest、审计链 `verify_chain()` True，并记录 RTO。
