import paramiko
from scp import SCPClient
from deploy_vps import HOST, USER, PASS

print(f"Connecting to {USER}@{HOST}...")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

print("Uploading test_positions.py...")
with SCPClient(ssh.get_transport()) as scp:
    scp.put("test_positions.py", remote_path="/home/ubuntu/auto-trade-bot/test_positions.py")

print("--- EXECUTING TEST ON VPS ---")
stdin, stdout, stderr = ssh.exec_command("cd /home/ubuntu/auto-trade-bot && venv/bin/python test_positions.py")
print(stdout.read().decode())
err = stderr.read().decode()
if err:
    print("--- ERRORS ---")
    print(err)

ssh.close()
