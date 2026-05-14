import paramiko
from deploy_vps import HOST, USER, PASS

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

print("--- CRONTAB ---")
stdin, stdout, stderr = ssh.exec_command("crontab -l")
print(stdout.read().decode(errors='ignore'))

ssh.close()
