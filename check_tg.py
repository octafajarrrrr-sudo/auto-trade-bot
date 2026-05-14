import paramiko
from deploy_vps import HOST, USER, PASS

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

token = "8737866685:AAFYasxC_pV6cK73YPZl-Ix_iyPd33OyH-Y"

print("--- TELEGRAM WEBHOOK INFO ---")
stdin, stdout, stderr = ssh.exec_command(f"curl -s https://api.telegram.org/bot{token}/getWebhookInfo")
print(stdout.read().decode())

print("--- TELEGRAM GET UPDATES CHECK ---")
# Try to get updates to see the exact error
stdin, stdout, stderr = ssh.exec_command(f"curl -s https://api.telegram.org/bot{token}/getUpdates")
print(stdout.read().decode())

ssh.close()
