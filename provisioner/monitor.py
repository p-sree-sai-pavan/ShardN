"""ShardN — Shard Health Monitor

Polls each shard every POLL_INTERVAL seconds via PgBouncer.
When a shard exceeds connection or latency thresholds, triggers
the auto-provisioner to spin up a new PostgreSQL instance.
"""

import asyncio
import json
import logging
import os
import time

import asyncpg

from provision import provision_new_shard

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("monitor")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
PGBOUNCER_HOST      = os.getenv("PGBOUNCER_HOST", "pgbouncer")
PGBOUNCER_PORT      = int(os.getenv("PGBOUNCER_PORT", "6432"))
PG_USER             = os.getenv("POSTGRES_USER", "postgres")
PG_PASS             = os.getenv("POSTGRES_PASSWORD", "postgres")
POLL_INTERVAL       = int(os.getenv("POLL_INTERVAL", "30"))
CONN_THRESHOLD_PCT  = float(os.getenv("CONN_THRESHOLD_PCT", "80"))
LATENCY_THRESHOLD_MS = float(os.getenv("LATENCY_THRESHOLD_MS", "500"))


async def check_shard(db_name: str) -> dict:
    """Return health metrics for a single shard."""
    try:
        conn = await asyncpg.connect(
            host=PGBOUNCER_HOST,
            port=PGBOUNCER_PORT,
            database=db_name,
            user=PG_USER,
            password=PG_PASS,
            statement_cache_size=0,
            timeout=5,
        )

        # Active connections on the underlying PostgreSQL
        active = await conn.fetchval(
            "SELECT count(*) FROM pg_stat_activity WHERE state = 'active'"
        )
        max_conn = int(await conn.fetchval("SHOW max_connections"))
        usage_pct = (active / max_conn) * 100

        # Simple latency probe
        t0 = time.monotonic()
        await conn.fetchval("SELECT 1")
        latency_ms = (time.monotonic() - t0) * 1000

        await conn.close()

        healthy = (
            usage_pct < CONN_THRESHOLD_PCT
            and latency_ms < LATENCY_THRESHOLD_MS
        )
        return {
            "shard": db_name,
            "active_conn": active,
            "usage_pct": round(usage_pct, 1),
            "latency_ms": round(latency_ms, 2),
            "healthy": healthy,
        }
    except Exception as exc:
        log.error("Health check failed for %s: %s", db_name, exc)
        return {"shard": db_name, "healthy": False, "error": str(exc)}


async def run():
    """Main monitoring loop."""
    shard_dbs: list[str] = json.loads(
        os.getenv("SHARD_DBS", '["shard_0","shard_1"]')
    )

    # Give other services time to start
    log.info("Waiting 15 s for services to initialise ...")
    await asyncio.sleep(15)

    while True:
        log.info("--- health check ---")
        overloaded: list[str] = []

        for db in shard_dbs:
            result = await check_shard(db)
            tag = "OK" if result.get("healthy") else "WARN"
            log.info("[%s] %s  %s", tag, db, result)
            if not result.get("healthy"):
                overloaded.append(db)

        if overloaded:
            log.warning(
                "Overloaded shards: %s — considering provisioning", overloaded
            )
            new_id = len(shard_dbs)
            ok = await provision_new_shard(new_id)
            if ok:
                shard_dbs.append(f"shard_{new_id}")

        await asyncio.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    asyncio.run(run())
