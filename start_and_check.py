import paramiko
from deploy_vps import HOST, USER, PASS

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

# Stop and start freshly
ssh.exec_command("sudo systemctl stop auto-trade-bot.service")
ssh.exec_command("sudo systemctl start auto-trade-bot.service")

# Wait a few seconds for bot to initialize
import time
time.sleep(5)

print("--- BOT LOGS ---")
stdin, stdout, stderr = ssh.exec_command("sudo journalctl -u auto-trade-bot.service -n 20 --no-pager")
print(stdout.read().decode())

ssh.close()
