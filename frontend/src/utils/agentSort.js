const SORT_ACCESSORS = {
  status: (agent) => (agent.connectivity_state === 'online' ? 1 : 0),
  lifecycle: (agent) =>
    agent.lifecycle_state === 'active' ? 2 : agent.lifecycle_state === 'suspended' ? 1 : 0,
  health: (agent) => (agent.health_state === 'healthy' ? 1 : 0),
  last_seen: (agent) => agent.last_seen || agent.last_health_check?.timestamp || '',
  name: (agent) => (agent.name || agent.device_id || '').toLowerCase(),
  site: (agent) => (agent.site_name || agent.site_id || '').toLowerCase(),
  device_id: (agent) => agent.device_id,
};

/** Return a sorted copy of the agent list for the Agents page table. */
export function sortAgents(agents, sortConfig) {
  const accessor = SORT_ACCESSORS[sortConfig?.key];
  if (!accessor) return [...agents];
  const direction = sortConfig.direction === 'asc' ? 1 : -1;
  return [...agents].sort((a, b) => {
    const aValue = accessor(a);
    const bValue = accessor(b);
    if (aValue < bValue) return -direction;
    if (aValue > bValue) return direction;
    return 0;
  });
}
