import asyncio
import logging
import time
import psutil
from core.config import TELEGRAM_CHAT_ID

logger = logging.getLogger(__name__)

# Constants
CHECK_INTERVAL_MINUTES = 15
MAX_ERRORS_BEFORE_ALERT = 3
BINANCE_TIMEOUT_MS = 2000
CPU_WARN_PERCENT = 90.0
RAM_WARN_PERCENT = 90.0

async def check_binance_latency(app) -> tuple[bool, int]:
    """Pings Binance and returns (is_ok, latency_ms)."""
    try:
        import aiohttp
        start = time.perf_counter()
        async with aiohttp.ClientSession() as session:
            # Using Binance API ping endpoint
            async with session.get("https://fapi.binance.com/fapi/v1/ping", timeout=3.0) as resp:
                if resp.status == 200:
                    latency = int((time.perf_counter() - start) * 1000)
                    return (True, latency)
                else:
                    return (False, -1)
    except Exception as e:
        logger.debug(f"Binance ping error: {e}")
        return (False, -1)

def check_system_resources() -> tuple[bool, str]:
    """Checks CPU and RAM. Returns (is_ok, warning_message)."""
    try:
        cpu = psutil.cpu_percent(interval=1.0)
        ram = psutil.virtual_memory().percent
        
        warn = []
        if cpu > CPU_WARN_PERCENT:
            warn.append(f"CPU usage {cpu}% (>{CPU_WARN_PERCENT}%)")
        if ram > RAM_WARN_PERCENT:
            warn.append(f"RAM usage {ram}% (>{RAM_WARN_PERCENT}%)")
            
        if warn:
            return (False, " | ".join(warn))
        return (True, f"CPU: {cpu}% | RAM: {ram}%")
    except Exception as e:
        logger.error(f"System monitor error: {e}")
        return (True, "Error checking resources")

async def health_check_loop(app):
    """Background task to monitor bot health."""
    logger.info("Health check loop started.")
    error_count = 0
    
    # Wait a bit before first check
    await asyncio.sleep(60)
    
    while True:
        try:
            binance_ok, latency = await check_binance_latency(app)
            sys_ok, sys_msg = check_system_resources()
            
            issues = []
            if not binance_ok:
                issues.append("Binance API unreachable or timeout.")
            elif latency > BINANCE_TIMEOUT_MS:
                issues.append(f"Binance API high latency: {latency}ms")
                
            if not sys_ok:
                issues.append(f"System Resource Warning: {sys_msg}")
                
            if issues:
                error_count += 1
                logger.warning(f"[HealthCheck] Fail {error_count}/{MAX_ERRORS_BEFORE_ALERT}: {'; '.join(issues)}")
                
                if error_count >= MAX_ERRORS_BEFORE_ALERT:
                    alert_msg = "🚨 *HEALTH CHECK ALERT* 🚨\n\n"
                    alert_msg += "\n".join(f"• {i}" for i in issues)
                    alert_msg += f"\n\n_Please check the VPS or Bot logs._"
                    
                    if TELEGRAM_CHAT_ID:
                        try:
                            await app.bot.send_message(
                                chat_id=TELEGRAM_CHAT_ID,
                                text=alert_msg,
                                parse_mode="Markdown"
                            )
                        except Exception as e:
                            logger.error(f"Failed to send health alert: {e}")
                    
                    # Reset counter after sending alert to avoid spamming
                    error_count = 0
            else:
                # Reset on healthy check
                error_count = 0
                logger.debug(f"[HealthCheck] OK (Latency: {latency}ms, {sys_msg})")
                
        except asyncio.CancelledError:
            logger.info("Health check loop stopped.")
            break
        except Exception as e:
            logger.error(f"Error in health check loop: {e}")
            
        await asyncio.sleep(CHECK_INTERVAL_MINUTES * 60)
