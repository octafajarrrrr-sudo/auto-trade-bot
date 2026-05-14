import paramiko
import sys
from deploy_vps import HOST, USER, PASS

sys.stdout.reconfigure(encoding='utf-8')

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

print("--- MENCARI SEMUA PROSES PYTHON ---")
stdin, stdout, stderr = ssh.exec_command("ps auxww | grep python")
print(stdout.read().decode(errors='ignore'))

print("--- MENCARI SESSION TMUX ---")
stdin, stdout, stderr = ssh.exec_command("tmux ls")
print(stdout.read().decode(errors='ignore'))

print("--- MENGHENTIKAN SEMUA SERVICE KITA DULU ---")
ssh.exec_command("sudo systemctl stop auto-trade-bot.service")
ssh.exec_command("sudo systemctl stop auto-trade-dashboard.service")
ssh.exec_command("tmux kill-session -t bot")

print("--- MEMASTIKAN DIREKTORI auto-scan-bot TERHAPUS ---")
stdin, stdout, stderr = ssh.exec_command("ls -la /home/ubuntu | grep auto")
print(stdout.read().decode(errors='ignore'))

ssh.close()
