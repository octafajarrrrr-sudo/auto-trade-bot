import paramiko
from scp import SCPClient
from deploy_vps import HOST, USER, PASS
import time

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

print("Mengupload main.py terbaru...")
with SCPClient(ssh.get_transport()) as scp:
    scp.put("main.py", remote_path="~/auto-trade-bot/")

print("Restarting auto-trade-bot.service...")
ssh.exec_command("sudo systemctl restart auto-trade-bot.service")

print("Selesai mengupdate!")
ssh.close()
