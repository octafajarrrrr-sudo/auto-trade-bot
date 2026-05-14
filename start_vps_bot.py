import paramiko
from deploy_vps import HOST, USER, PASS, REMOTE_DIR

print("Starting bot on VPS inside tmux session...")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

# Start main.py in a tmux session named 'bot'
# If session exists, kill it first
ssh.exec_command("tmux kill-session -t bot")

# Create new session in background, activate venv, and run bot
cmd = f"cd {REMOTE_DIR} && tmux new-session -d -s bot 'source venv/bin/activate && python main.py'"
ssh.exec_command(cmd)

# Check if tmux is running
stdin, stdout, stderr = ssh.exec_command("tmux ls")
print(f"Tmux sessions:\n{stdout.read().decode()}")

print("Done. The bot is now running live on the VPS!")
print("To check the output yourself, log into the VPS via SSH and run:")
print("  tmux attach -t bot")

ssh.close()
