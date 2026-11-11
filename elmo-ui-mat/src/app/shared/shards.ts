// Shards: texts shared by the shards page and the allocation explain panel

// What ES means by each unassigned reason (UnassignedInfo.Reason)
export const UNASSIGNED_REASONS: Record<string, string> = {
  INDEX_CREATED: 'Index just created, or the copy can never be allocated (e.g. more replicas than nodes)',
  CLUSTER_RECOVERED: 'Full cluster restart',
  INDEX_REOPENED: 'Index reopened',
  DANGLING_INDEX_IMPORTED: 'Dangling index imported',
  NEW_INDEX_RESTORED: 'Restored into a new index',
  EXISTING_INDEX_RESTORED: 'Restored into a closed index',
  REPLICA_ADDED: 'Replica count increased',
  ALLOCATION_FAILED: 'Allocation failed (retried up to index.allocation.max_retries)',
  NODE_LEFT: 'The node holding it left the cluster',
  NODE_RESTARTING: 'The node holding it is restarting (shutdown API)',
  REROUTE_CANCELLED: 'Cancelled by a reroute command',
  REINITIALIZED: 'Shadow replica reinitialized',
  REALLOCATED_REPLICA: 'A better replica location was found',
  PRIMARY_FAILED: 'Its primary failed',
  FORCED_EMPTY_PRIMARY: 'Forced to an empty primary',
  MANUAL_ALLOCATION: 'Allocated manually',
  INDEX_CLOSED: 'Index closed',
  RESHARD_ADDED: 'Shard count increased',
};
