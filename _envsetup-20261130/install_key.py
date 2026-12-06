#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Install the local ~/.ssh/autodl_3090.pub into the remote authorized_keys.

Password is read ONLY from environment variable SSH_PW (never written to disk,
never printed). Exit 0 = key installed (or already present) and verified.
"""
import base64
import hashlib
import os
import sys

import paramiko

HOST = "connect.westd.seetacloud.com"
PORT = int(os.environ.get("SSH_PORT", "19130"))
USER = "root"
KEY = os.path.join(os.path.expanduser("~"), ".ssh", "autodl_3090")

pw = os.environ.get("SSH_PW", "")
if not pw:
    print("FATAL: SSH_PW env var not set")
    sys.exit(2)

with open(KEY + ".pub", "r", encoding="utf-8") as f:
    pub = f.read().strip()
blob = pub.split()[1]
fp = "SHA256:" + base64.b64encode(
    hashlib.sha256(base64.b64decode(blob.encode())).digest()
).decode().rstrip("=")

cmd = r"""
set -e
mkdir -p /root/.ssh
chmod 700 /root/.ssh
touch /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys
if grep -qxF '%s' /root/.ssh/authorized_keys; then
  echo "KEY_PRESENT_ALREADY"
else
  printf '%%s\n' '%s' >> /root/.ssh/authorized_keys
  echo "KEY_APPENDED"
fi
echo "LINES=$(wc -l < /root/.ssh/authorized_keys)"
echo "PERM_DIR=$(stat -c %%a /root/.ssh)"
echo "PERM_FILE=$(stat -c %%a /root/.ssh/authorized_keys)"
""" % (pub, pub)

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
try:
    c.connect(HOST, port=PORT, username=USER, password=pw,
              timeout=25, banner_timeout=30, auth_timeout=30,
              look_for_keys=False, allow_agent=False)
except Exception as e:
    print("PASSWORD_AUTH_FAILED: %s: %s" % (type(e).__name__, e))
    sys.exit(1)

stdin, stdout, stderr = c.exec_command(cmd)
out = stdout.read().decode("utf-8", "replace")
err = stderr.read().decode("utf-8", "replace")
rc = stdout.channel.recv_exit_status()
c.close()
print("REMOTE_RC=%d" % rc)
print(out.strip())
if err.strip():
    print("STDERR=" + err.strip())
print("PUBKEY_FP=" + fp)
print("PUBKEY_COMMENT=" + (pub.split()[2] if len(pub.split()) > 2 else ""))
sys.exit(0 if rc == 0 else 1)
