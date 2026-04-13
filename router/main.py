"""ShardN — FastAPI Shard Router

Receives all read/write requests, checks Redis cache first, then routes
to the correct PostgreSQL shard via PgBouncer using key-hash routing.
"""

import json
import os
from contextlib import asynccontextmanager

import asyncpg
import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from hasher import get_shard_id
from registry import ShardRegistry

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
PGBOUNCER_HOST = os.getenv("PGBOUNCER_HOST", "pgbouncer")
PGBOUNCER_PORT = int(os.getenv("PGBOUNCER_PORT", "6432"))
PG_USER        = os.getenv("POSTGRES_USER", "postgres")
PG_PASS        = os.getenv("POSTGRES_PASSWORD", "postgres")
REDIS_URL      = os.getenv("REDIS_URL", "redis://redis:6379")
CACHE_TTL      = int(os.getenv("CACHE_TTL", "300"))

INITIAL_SHARDS = json.loads(
    os.getenv(
        "INITIAL_SHARDS",
        '[{"id":0,"db":"shard_0"},{"id":1,"db":"shard_1"}]',
    )
)

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
registry = ShardRegistry()
pools: dict[int, asyncpg.Pool] = {}
cache: aioredis.Redis | None = None


# ---------------------------------------------------------------------------
# Lifespan (startup / shutdown)
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(_app: FastAPI):
    global cache

    # --- startup ---
    cache = aioredis.from_url(REDIS_URL, decode_responses=True)

    for shard in INITIAL_SHARDS:
        sid = shard["id"]
        pool = await asyncpg.create_pool(
            host=PGBOUNCER_HOST,
            port=PGBOUNCER_PORT,
            database=shard["db"],
            user=PG_USER,
            password=PG_PASS,
            min_size=2,
            max_size=10,
            # PgBouncer transaction-mode doesn't support prepared statements
            statement_cache_size=0,
        )
        pools[sid] = pool
        registry.register(sid, {"db": shard["db"]})

    yield

    # --- shutdown ---
    for pool in pools.values():
        await pool.close()
    if cache:
        await cache.aclose()


app = FastAPI(title="ShardN Router", lifespan=lifespan)


# ---------------------------------------------------------------------------
# Request model
# ---------------------------------------------------------------------------
class UserIn(BaseModel):
    id: int
    username: str
    email: str


# ---------------------------------------------------------------------------
# Internal helper
# ---------------------------------------------------------------------------
def _pool_for(key) -> tuple[asyncpg.Pool, int]:
    """Resolve the asyncpg pool for the shard that owns *key*."""
    shard_id = get_shard_id(key, registry.count)
    pool = pools.get(shard_id)
    if pool is None:
        raise HTTPException(503, detail=f"Shard {shard_id} unavailable")
    return pool, shard_id


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.get("/api/users/{user_id}")
async def get_user(user_id: int):
    """Read a user — cache-first, then shard lookup."""
    cache_key = f"user:{user_id}"

    # 1. Cache hit?
    cached = await cache.get(cache_key)
    if cached:
        return {"source": "cache", "data": json.loads(cached)}

    # 2. Route to the correct shard
    pool, shard_id = _pool_for(user_id)
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM users WHERE id = $1", user_id)

    if row is None:
        raise HTTPException(404, detail="User not found")

    data = {
        "id": row["id"],
        "username": row["username"],
        "email": row["email"],
        "created_at": row["created_at"].isoformat(),
    }

    # 3. Populate cache for next read
    await cache.set(cache_key, json.dumps(data), ex=CACHE_TTL)
    return {"source": f"shard_{shard_id}", "data": data}


@app.post("/api/users", status_code=201)
async def create_user(user: UserIn):
    """Write a user to the correct shard."""
    pool, shard_id = _pool_for(user.id)

    async with pool.acquire() as conn:
        try:
            await conn.execute(
                "INSERT INTO users (id, username, email) VALUES ($1, $2, $3)",
                user.id,
                user.username,
                user.email,
            )
        except asyncpg.UniqueViolationError:
            raise HTTPException(409, detail="User already exists")

    # Invalidate cache so next read gets fresh data
    await cache.delete(f"user:{user.id}")
    return {"shard": shard_id, "id": user.id}


@app.delete("/api/users/{user_id}")
async def delete_user(user_id: int):
    """Delete a user from the correct shard."""
    pool, shard_id = _pool_for(user_id)

    async with pool.acquire() as conn:
        result = await conn.execute("DELETE FROM users WHERE id = $1", user_id)

    if result == "DELETE 0":
        raise HTTPException(404, detail="User not found")

    await cache.delete(f"user:{user_id}")
    return {"deleted": user_id, "shard": shard_id}


@app.get("/health")
async def health():
    """Liveness / readiness probe."""
    return {"status": "ok", "shards": registry.count}


@app.get("/shards")
async def list_shards():
    """Return the current shard registry."""
    return {"total": registry.count, "shards": registry.all()}
