import paramiko
from scp import SCPClient
import os
import time

HOST = "43.133.144.105"
USER = "ubuntu"
PASS = "rocket-78$-nebula"
REMOTE_DIR = "~/auto-scan-bot"

def run_ssh_command(ssh, cmd):
    print(f"Running: {cmd}")
    stdin, stdout, stderr = ssh.exec_command(cmd)
    
    # Wait for the command to finish
    exit_status = stdout.channel.recv_exit_status()
    
    out = stdout.read().decode().strip()
    err = stderr.read().decode().strip()
    
    if out:
        print(f"STDOUT:\n{out}")
    if err:
        print(f"STDERR:\n{err}")
    return exit_status, out

def deploy():
    print(f"Connecting to {USER}@{HOST}...")
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    
    try:
        ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)
        print("Connected successfully!")
        
        # 1. Create directory
        run_ssh_command(ssh, f"mkdir -p {REMOTE_DIR}")
        
        # 2. Transfer files
        print(f"\nTransferring files to {REMOTE_DIR}...")
        
        with SCPClient(ssh.get_transport()) as scp:
            local_dir = os.getcwd()
            # List of specific files to transfer instead of whole directory (safer, faster)
            files_to_transfer = [
                "main.py", "bot.py", "backtest.py", "dashboard.py", "requirements.txt", ".env", "deploy.sh"
            ]
            folders_to_transfer = [
                "core", "analysis", "data", "execution"
            ]
            
            for file in files_to_transfer:
                if os.path.exists(file):
                    scp.put(file, remote_path=REMOTE_DIR)
                    print(f"  Transferred {file}")
            
            for folder in folders_to_transfer:
                if os.path.exists(folder):
                    scp.put(folder, recursive=True, remote_path=REMOTE_DIR)
                    print(f"  Transferred {folder}/")
                    
        print("Transfer complete!")
        
        # 3. Install dependencies and run on VPS
        print("\nSetting up environment on VPS...")
        
        setup_cmds = [
            f"cd {REMOTE_DIR} && sudo apt update",
            f"cd {REMOTE_DIR} && sudo apt install -y python3-pip python3-venv tmux",
            f"cd {REMOTE_DIR} && python3 -m venv venv",
            f"cd {REMOTE_DIR} && source venv/bin/activate && pip install -r requirements.txt"
        ]
        
        for cmd in setup_cmds:
            run_ssh_command(ssh, cmd)
            
        print("\nDeployment ready on VPS. You can SSH in and run:")
        print(f"ssh {USER}@{HOST}")
        print(f"cd {REMOTE_DIR}")
        print("source venv/bin/activate")
        print("python main.py")
        
    except Exception as e:
        print(f"Error: {e}")
    finally:
        ssh.close()
        print("Connection closed.")

if __name__ == "__main__":
    deploy()
