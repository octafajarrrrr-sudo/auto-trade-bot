import paramiko
from deploy_vps import HOST, USER, PASS
import time

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

print("Mematikan proses nagasaki...")
ssh.exec_command("pkill -f nagasaki")
# Tunggu sebentar
time.sleep(2)

print("Memeriksa apakah nagasaki sudah mati...")
stdin, stdout, stderr = ssh.exec_command("ps aux | grep nagasaki | grep -v grep")
out = stdout.read().decode().strip()
if not out:
    print("Nagasaki berhasil dimatikan.")
else:
    print(f"Masih ada proses nagasaki:\n{out}")

print("Merestart auto-trade-bot.service...")
ssh.exec_command("sudo systemctl restart auto-trade-bot.service")

time.sleep(5)
print("Mengecek log auto-trade-bot (terbaru)...")
stdin, stdout, stderr = ssh.exec_command("sudo journalctl -u auto-trade-bot.service -n 15 --no-pager")
print(stdout.read().decode())

ssh.close()
