import paramiko
from deploy_vps import HOST, USER, PASS

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

print("--- BOT LOGS (LATEST) ---")
stdin, stdout, stderr = ssh.exec_command("sudo journalctl -u auto-trade-bot.service -n 50 --no-pager")
print(stdout.read().decode())

ssh.close()
