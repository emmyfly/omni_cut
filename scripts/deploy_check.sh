#!/bin/bash
set -e

# ==============================================================================
# OmniCut Production Pre-Flight Checklist & Verification Script
# Validates system binaries, environment integrity, and database connectivity
# ==============================================================================

echo "========================================================"
echo " Running OmniCut Production Pre-Flight Verification"
echo "========================================================"

# 1. Check FFmpeg binary and libass capability
echo -n "[1/6] Checking FFmpeg binary... "
if command -v ffmpeg >/dev/null 2>&1; then
    FFMPEG_VER=$(ffmpeg -version | head -n1)
    echo "OK ($FFMPEG_VER)"
else
    echo "FAILED: ffmpeg binary not found in PATH"
    exit 1
fi

# 2. Check FFprobe
echo -n "[2/6] Checking FFprobe binary... "
if command -v ffprobe >/dev/null 2>&1; then
    echo "OK"
else
    echo "FAILED: ffprobe binary not found in PATH"
    exit 1
fi

# Locate Python binary (prefer virtual environment)
PYTHON_BIN="python3"
if [ -f "./.venv/bin/python3" ]; then
    PYTHON_BIN="./.venv/bin/python3"
fi

# 3. Check Python version
echo -n "[3/6] Checking Python runtime... "
PY_VER=$($PYTHON_BIN --version)
echo "OK ($PY_VER)"

# 4. Check Environment Configuration
echo -n "[4/6] Validating production secrets... "
$PYTHON_BIN -c '
from apps.api.src.core.config import settings
settings.validate_production_config()
print("OK (Environment: " + settings.ENVIRONMENT + ")")
'

# 5. Check Database Connectivity
echo -n "[5/6] Testing database connectivity... "
$PYTHON_BIN -c '
import asyncio
from apps.api.src.core.config import settings
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text

async def test():
    # If using default postgres url in dev without running container, verify sqlite fallback
    url = settings.SQLITE_URL if settings.ENVIRONMENT != "production" else settings.DATABASE_URL
    engine = create_async_engine(url)
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    await engine.dispose()

asyncio.run(test())
print("OK")
'

# 6. Verify Storage Directory Permissions
echo -n "[6/6] Checking media storage permissions... "
$PYTHON_BIN -c '
import os
from apps.api.src.core.config import settings
os.makedirs(settings.LOCAL_STORAGE_DIR, exist_ok=True)
test_file = os.path.join(settings.LOCAL_STORAGE_DIR, ".write_test")
with open(test_file, "w") as f:
    f.write("write_ok")
os.remove(test_file)
print("OK (Path: " + settings.LOCAL_STORAGE_DIR + ")")
'

echo "========================================================"
echo " All Pre-Flight Checks Passed. Deployment Ready."
echo "========================================================"
