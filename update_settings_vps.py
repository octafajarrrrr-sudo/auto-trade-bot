import paramiko
from deploy_vps import HOST, USER, PASS

setup_script = """
import json
import os

SETTINGS_FILE = '/home/ubuntu/auto-trade-bot/core/settings.json'

# Load existing
data = {}
if os.path.exists(SETTINGS_FILE):
    with open(SETTINGS_FILE, 'r') as f:
        data = json.load(f)

# Update settings
data['min_score'] = 6
data['max_results'] = 800
data['min_mcap_usd'] = 5000000
data['max_open_positions'] = 2
data['leverage'] = 10
data['margin_value'] = 2.0  # 2% risk

with open(SETTINGS_FILE, 'w') as f:
    json.dump(data, f, indent=2)

print("Settings updated to: threshold=6, max_scan=800, min_mcap=5M, max_open=2, lev=10")
"""

ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

print("Mengupdate settings di VPS...")
stdin, stdout, stderr = ssh.exec_command(f'python3 -c "{setup_script}"')
print(stdout.read().decode())

print("Merestart auto-trade-bot.service...")
ssh.exec_command("sudo systemctl restart auto-trade-bot.service")

print("Selesai mengupdate settings dan merestart bot di VPS!")
ssh.close()
