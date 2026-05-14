import paramiko
from deploy_vps import HOST, USER, PASS

setup_script = """#!/bin/bash
# Matikan proses yang sudah jalan
echo "Mematikan proses bot lama..."
tmux kill-session -t bot 2>/dev/null
pkill -f "python main.py" 2>/dev/null
pkill -f "python dashboard.py" 2>/dev/null
pkill -f "auto-scan-bot" 2>/dev/null

# Ganti nama direktori jika ada
if [ -d "/home/ubuntu/auto-scan-bot" ]; then
    echo "Mengganti nama direktori menjadi auto-trade-bot..."
    mv /home/ubuntu/auto-scan-bot /home/ubuntu/auto-trade-bot
fi

# Buat service untuk Bot Utama
echo "Membuat systemd service untuk Bot..."
cat <<EOF | sudo tee /etc/systemd/system/auto-trade-bot.service
[Unit]
Description=Auto Trade Bot (Telegram & Scanner)
After=network.target

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/auto-trade-bot
Environment="PATH=/home/ubuntu/auto-trade-bot/venv/bin"
ExecStart=/home/ubuntu/auto-trade-bot/venv/bin/python main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# Buat service untuk Dashboard
echo "Membuat systemd service untuk Dashboard..."
cat <<EOF | sudo tee /etc/systemd/system/auto-trade-dashboard.service
[Unit]
Description=Auto Trade Dashboard (Flask Web UI)
After=network.target

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/auto-trade-bot
Environment="PATH=/home/ubuntu/auto-trade-bot/venv/bin"
ExecStart=/home/ubuntu/auto-trade-bot/venv/bin/python dashboard.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# Reload dan jalankan service
echo "Reload systemd daemon..."
sudo systemctl daemon-reload

echo "Mengaktifkan dan menjalankan services..."
sudo systemctl enable auto-trade-bot.service
sudo systemctl enable auto-trade-dashboard.service

sudo systemctl restart auto-trade-bot.service
sudo systemctl restart auto-trade-dashboard.service

echo "Menunggu 5 detik untuk memastikan service berjalan..."
sleep 5

echo ""
echo "--- STATUS AUTO-TRADE-BOT ---"
sudo systemctl status auto-trade-bot.service --no-pager | head -n 15

echo ""
echo "--- STATUS AUTO-TRADE-DASHBOARD ---"
sudo systemctl status auto-trade-dashboard.service --no-pager | head -n 15
"""

print(f"Menghubungkan ke {HOST} untuk setup Systemd...")
ssh = paramiko.SSHClient()
ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
ssh.connect(hostname=HOST, username=USER, password=PASS, timeout=15)

# Tulis script ke file di VPS
print("Mengirim script setup ke VPS...")
stdin, stdout, stderr = ssh.exec_command("cat > /tmp/setup_systemd.sh")
stdin.write(setup_script)
stdin.close()
stdout.channel.recv_exit_status()

# Eksekusi script
print("Menjalankan script setup (mengganti nama folder & membuat systemd)...")
stdin, stdout, stderr = ssh.exec_command("bash /tmp/setup_systemd.sh")

# Print live output
exit_status = stdout.channel.recv_exit_status()
print(stdout.read().decode())
err = stderr.read().decode()
if err:
    print(f"Error: {err}")

ssh.close()
print("Selesai!")
