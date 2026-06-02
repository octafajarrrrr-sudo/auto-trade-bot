import paramiko
from scp import SCPClient
import os
import shutil

HOST = "43.133.144.105"
USER = "ubuntu"
PASS = "rocket-78$-nebula"
REMOTE_DIR = "/home/ubuntu/auto-trade-bot"

def run_ssh_command(ssh, cmd):
    print(f"Running: {cmd}")
    stdin, stdout, stderr = ssh.exec_command(cmd)
    exit_status = stdout.channel.recv_exit_status()
    out = stdout.read().decode().strip()
    err = stderr.read().decode().strip()
    return exit_status, out, err

def pull():
    print(f"Connecting to {USER}@{HOST}...")
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    
    try:
        ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)
        print("Connected successfully!")
        
        local_dir = os.getcwd()
        print(f"Local working directory: {local_dir}")
        
        # 1. Define files and directories to download
        files_to_download = [
            "main.py", "bot.py", "dashboard.py", "requirements.txt", 
            ".env", "settings.json", "risk_manager.py", "risk_state.json",
            "manual_trigger.py", "vps_backtest.py", "backtest.py", "deploy.sh",
            "auto_trade.db", "journal.db", "trades.db"
        ]
        
        folders_to_download = [
            "core", "analysis", "data", "execution", "templates"
        ]
        
        # Backup existing local files/folders just in case
        backup_dir = os.path.join(local_dir, "local_backup_before_pull")
        if os.path.exists(backup_dir):
            shutil.rmtree(backup_dir)
        os.makedirs(backup_dir)
        print(f"Created temporary backup of local files at {backup_dir}")
        
        with SCPClient(ssh.get_transport()) as scp:
            # First, backup existing local files and download new ones
            for file in files_to_download:
                local_path = os.path.join(local_dir, file)
                if os.path.exists(local_path):
                    shutil.copy2(local_path, os.path.join(backup_dir, file))
                
                remote_path = f"{REMOTE_DIR}/{file}"
                print(f"Downloading {file}...")
                try:
                    # Check if file exists on remote
                    stdin, stdout, stderr = ssh.exec_command(f"ls {remote_path}")
                    if stdout.channel.recv_exit_status() == 0:
                        scp.get(remote_path, local_dir)
                        print(f"  Successfully downloaded {file}")
                    else:
                        print(f"  Skipped {file} (not found on remote)")
                except Exception as e:
                    print(f"  Error downloading {file}: {e}")
            
            # Download folders
            for folder in folders_to_download:
                local_folder_path = os.path.join(local_dir, folder)
                if os.path.exists(local_folder_path):
                    # Backup to backup_dir
                    shutil.copytree(local_folder_path, os.path.join(backup_dir, folder))
                    # Remove local folder to prevent nested copy or leftover files
                    shutil.rmtree(local_folder_path)
                
                remote_path = f"{REMOTE_DIR}/{folder}"
                print(f"Downloading folder {folder}/...")
                try:
                    stdin, stdout, stderr = ssh.exec_command(f"ls -d {remote_path}")
                    if stdout.channel.recv_exit_status() == 0:
                        scp.get(remote_path, local_dir, recursive=True)
                        print(f"  Successfully downloaded {folder}/")
                    else:
                        print(f"  Skipped {folder}/ (not found on remote)")
                except Exception as e:
                    print(f"  Error downloading folder {folder}/: {e}")
                    
        print("\nAll requested files have been successfully pulled and overwritten to your local storage!")
        print(f"Original local files are backed up in: {backup_dir}")
        
    except Exception as e:
        print(f"Error: {e}")
    finally:
        ssh.close()
        print("Connection closed.")

if __name__ == "__main__":
    pull()
