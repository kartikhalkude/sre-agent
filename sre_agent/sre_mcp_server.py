"""Read-only SRE tools served over MCP (stdio)."""
import os
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import psutil
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("sre-tools")
LOG_DIR = Path(os.getenv("SRE_LOG_DIR", "/var/log")).resolve()


@mcp.tool()
def get_current_time(timezone: str = "UTC") -> dict:
    """Current time in an IANA timezone, e.g. Asia/Kolkata."""
    try:
        now = datetime.now(ZoneInfo(timezone))
    except Exception:
        return {"status": "error", "error": f"Unknown timezone: {timezone}"}
    return {"status": "success", "time": now.isoformat(timespec="seconds")}


@mcp.tool()
def system_health() -> dict:
    """CPU, memory, disk and uptime of the host running this server."""
    disk = psutil.disk_usage(os.path.abspath(os.sep))
    return {
        "cpu_percent": psutil.cpu_percent(interval=1),
        "memory_percent": psutil.virtual_memory().percent,
        "disk_percent": disk.percent,
        "disk_free_gb": round(disk.free / 1e9, 1),
        "uptime_hours": round((time.time() - psutil.boot_time()) / 3600, 1),
    }


@mcp.tool()
def top_processes(sort_by: str = "memory", limit: int = 5) -> list[dict]:
    """Top processes sorted by 'memory' or 'cpu'."""
    procs = list(psutil.process_iter(["pid", "name"]))
    for p in procs:  # prime the CPU counters
        try:
            p.cpu_percent()
        except psutil.Error:
            pass
    time.sleep(0.5)

    rows = []
    for p in procs:
        try:
            rows.append({
                "pid": p.pid,
                "name": p.info["name"],
                "cpu": p.cpu_percent(),
                "memory": round(p.memory_percent(), 2),
            })
        except psutil.Error:
            pass
    key = "cpu" if sort_by == "cpu" else "memory"
    return sorted(rows, key=lambda r: r[key], reverse=True)[: max(1, min(limit, 20))]


@mcp.tool()
def check_http(url: str) -> dict:
    """Send a GET request and report status code and latency."""
    if not url.startswith(("http://", "https://")):
        return {"status": "error", "error": "URL must start with http:// or https://"}
    start = time.perf_counter()
    try:
        with httpx.stream("GET", url, timeout=10) as r:
            code = r.status_code
    except httpx.HTTPError as e:
        return {"status": "down", "error": f"{type(e).__name__}: {e}"}
    return {
        "status": "up" if code < 400 else "unhealthy",
        "http_code": code,
        "latency_ms": round((time.perf_counter() - start) * 1000),
    }


@mcp.tool()
def list_logs() -> dict:
    """Show the log directory and the .log files in it. Call before tail_log."""
    files = sorted(p.name for p in LOG_DIR.glob("*.log") if p.is_file())
    return {"log_dir": str(LOG_DIR), "exists": LOG_DIR.is_dir(), "files": files[:100]}


@mcp.tool()
def tail_log(filename: str, lines: int = 50, contains: str = "") -> dict:
    """Last lines of a log file, optionally filtered. filename is relative to the log directory."""
    path = (LOG_DIR / filename).resolve()
    if not path.is_relative_to(LOG_DIR):
        return {"status": "error", "error": "Path is outside the log directory"}
    try:
        with path.open(errors="replace") as f:
            matches = (l.rstrip()[:500] for l in f if contains.lower() in l.lower())
            result = list(deque(matches, maxlen=max(1, min(lines, 200))))
    except OSError as e:
        return {"status": "error", "error": str(e)}
    return {"status": "success", "lines": result}


if __name__ == "__main__":
    mcp.run()  # stdio transport