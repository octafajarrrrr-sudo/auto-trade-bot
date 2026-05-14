import sys
import paramiko
from deploy_vps import HOST, USER, PASS

sys.stdout.reconfigure(encoding='utf-8')

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

stdin, stdout, stderr = ssh.exec_command("cd /home/ubuntu/auto-trade-bot && /home/ubuntu/auto-trade-bot/venv/bin/python vps_backtest.py")

print(stdout.read().decode(errors="ignore"))

ssh.close()
