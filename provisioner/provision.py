"""Auto-provisioner — spins up new PostgreSQL shard containers on demand.

Uses the Docker SDK to create containers on the same Docker network.
Requires /var/run/docker.sock to be mounted into this container.
"""

import logging
import os

import docker

log = logging.getLogger("provisioner")

NETWORK    = os.getenv("DOCKER_NETWORK", "shardn_default")
PG_PASSWORD = os.getenv("POSTGRES_PASSWORD", "postgres")


async def provision_new_shard(shard_id: int) -> bool:
    """Create and start a new PostgreSQL container for shard_<shard_id>.

    Returns True on success, False on failure.
    """
    container_name = f"shardn-shard-{shard_id + 1}"
    host_port = 5433 + shard_id

    try:
        client = docker.from_env()

        # If the container already exists, just ensure it's running
        try:
            existing = client.containers.get(container_name)
            if existing.status != "running":
                existing.start()
            log.info(
                "%s already exists (status: %s)", container_name, existing.status
            )
            return True
        except docker.errors.NotFound:
            pass

        log.info("Provisioning %s on host port %d ...", container_name, host_port)

        client.containers.run(
            image="postgres:16-alpine",
            name=container_name,
            detach=True,
            environment={
                "POSTGRES_DB": "sharddb",
                "POSTGRES_USER": "postgres",
                "POSTGRES_PASSWORD": PG_PASSWORD,
            },
            ports={"5432/tcp": host_port},
            network=NETWORK,
            restart_policy={"Name": "unless-stopped"},
        )

        log.info("Shard %s provisioned successfully", container_name)

        # NOTE: In a production system you would also:
        #   1. Apply the schema to the new shard
        #   2. Update PgBouncer config and send RELOAD
        #   3. Notify the router to update its registry
        #   4. Rebalance a subset of key-ranges to the new shard
        return True

    except Exception as exc:
        log.error("Provisioning failed for %s: %s", container_name, exc)
        return False
