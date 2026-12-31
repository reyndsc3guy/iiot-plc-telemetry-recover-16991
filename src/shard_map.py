"""Deterministic PLC to shard assignment for parallel recovery.

Replay parallelizes safely only when every frame for one PLC lands
on the same shard, because per PLC ordering and duplicate detection
are shard local invariants. Assignment uses CRC-32 of the PLC
identifier rather than the process randomized string hash, so two
gateway processes and two runs of the same recovery agree on the
map without coordinating. The shard count is configuration, and
changing it is a deliberate rebalancing act, not an accident of
restart order."""

import zlib


def shard_for(plc_id, shard_count):
    """Shard index for one PLC under the given shard count."""
    if shard_count <= 0:
        raise ValueError("shard_count must be > 0")
    return zlib.crc32(str(plc_id).encode("utf-8")) % shard_count


class ShardMap:
    """Stable assignment of PLC identifiers to numbered shards."""

    def __init__(self, shard_count=8):
        if shard_count <= 0:
            raise ValueError("shard_count must be > 0")
        self.shard_count = int(shard_count)

    def shard_for(self, plc_id):
        """Shard index for one PLC under this map."""
        return shard_for(plc_id, self.shard_count)

    def partition_frames(self, frames):
        """Group validated frames by shard, preserving input order."""
        partitions = {index: [] for index in range(self.shard_count)}
        for frame in frames:
            partitions[self.shard_for(frame.plc_id)].append(frame)
        return partitions

    def partition_raw(self, raw_frames):
        """Group raw frame mappings by shard using their plc_id field."""
        partitions = {index: [] for index in range(self.shard_count)}
        for raw in raw_frames:
            plc_id = raw.get("plc_id", "") if isinstance(raw, dict) else ""
            partitions[self.shard_for(plc_id)].append(raw)
        return partitions

    def distribution(self, plc_ids):
        """Count of the given PLCs landing on each shard."""
        counts = {index: 0 for index in range(self.shard_count)}
        for plc_id in plc_ids:
            counts[self.shard_for(plc_id)] += 1
        return counts

    def describe(self, plc_ids):
        """Assignment table for the given PLCs, sorted by PLC."""
        return {plc: self.shard_for(plc) for plc in sorted(plc_ids)}
