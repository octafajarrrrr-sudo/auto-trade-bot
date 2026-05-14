import paramiko
import sys
from deploy_vps import HOST, USER, PASS

sys.stdout.reconfigure(encoding='utf-8')

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

print("--- AUTO TRADE BOT STATUS ---")
stdin, stdout, stderr = ssh.exec_command("sudo systemctl status auto-trade-bot.service --no-pager | head -n 15")
print(stdout.read().decode(errors='ignore'))

print("\n--- AUTO TRADE DASHBOARD STATUS ---")
stdin, stdout, stderr = ssh.exec_command("sudo systemctl status auto-trade-dashboard.service --no-pager | head -n 15")
print(stdout.read().decode(errors='ignore'))

# Check process list to confirm the old ones are dead
print("\n--- PYTHON PROCESSES ---")
stdin, stdout, stderr = ssh.exec_command("ps aux | grep python")
print(stdout.read().decode(errors='ignore'))

ssh.close()
