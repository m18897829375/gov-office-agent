#!/usr/bin/env bash
# WP4 步骤 0：在目标机准备供应链闸门所需的 profile / allowlist / 占位 server
set -eu
SB=/root/gov-deploy/wp4
EV=/root/gov-deploy/wp4/evidence
mkdir -p "$EV" /etc/gov/profiles/linux /etc/gov/supply /root/nonet /root/gov/state

cp "$SB/deterministic_lab_server.py" /etc/gov/supply/deterministic_lab_server.py
chmod 644 /etc/gov/supply/deterministic_lab_server.py
SHA=$(sha256sum /etc/gov/supply/deterministic_lab_server.py | awk '{print $1}')
echo "lab_server_sha256=sha256:$SHA"

cat > /etc/gov/supply/allowlist-linux.yaml <<EOF
version: 1
updated_at: '2026-11-30'
owner: wp4-linux-deploy
notes:
- Linux 生产机 allowlist：只授权 deterministic-lab 一个 stdio server，
  command/args/server_file 三者与 profile 严格一致；路径全部为 Linux 绝对路径。
- 本文件由 WP4 部署脚本生成（sha256 现场计算），不得手工编辑；
  变更 server 或脚本必须重跑本脚本并复核 diff。
servers:
- name: deterministic-lab
  transport: stdio
  command: /root/gov/venv/bin/python
  args:
  - /etc/gov/supply/deterministic_lab_server.py
  cwd: /root/gov
  server_file: /etc/gov/supply/deterministic_lab_server.py
  server_file_sha256: sha256:$SHA
  network: none
  owner: wp4-linux-deploy
  added_by: wp4
  added_at: '2026-11-30'
  source_profile: /etc/gov/profiles/linux/cordis.patch.yml
  tools:
  - name: read_doc
    conditional: false
EOF

cat > /etc/gov/profiles/linux/cordis.patch.yml <<'YML'
# WP4 Linux 部署 profile —— 仅供 supply/startup_guard.py 做静态闸门校验
version: 1
name: linux-deploy
insert:
  - id: mcp-deterministic-lab
    name: '@deepseek-ai/dsh-mcp-client'
    config:
      serverName: deterministic-lab
      transport: stdio
      command: /root/gov/venv/bin/python
      args:
        - /etc/gov/supply/deterministic_lab_server.py
      cwd: /root/gov
YML

echo "=== allowlist ==="; cat /etc/gov/supply/allowlist-linux.yaml
echo "=== profile ==="; cat /etc/gov/profiles/linux/cordis.patch.yml
