import paramiko
from deploy_vps import HOST, USER, PASS

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

stdin, stdout, stderr = ssh.exec_command("tmux capture-pane -t bot -p | tail -n 25")
out = stdout.read().decode()

print("\n--- LIVE BOT OUTPUT ---")
print(out)
print("-----------------------")

ssh.close()
