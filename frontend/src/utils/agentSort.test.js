import { describe, it, expect } from 'vitest';
import { sortAgents } from './agentSort';

const agents = [
  {
    device_id: 'b',
    name: 'Beta',
    site_name: 'South',
    connectivity_state: 'offline',
    lifecycle_state: 'suspended',
    health_state: 'unknown',
  },
  {
    device_id: 'a',
    name: 'Alpha',
    site_name: 'North',
    connectivity_state: 'online',
    lifecycle_state: 'active',
    health_state: 'healthy',
  },
];

describe('sortAgents', () => {
  it('sorts by status, lifecycle, health, and text fields', () => {
    expect(sortAgents(agents, { key: 'status', direction: 'asc' }).map((a) => a.device_id)).toEqual(
      ['b', 'a']
    );
    expect(
      sortAgents(agents, { key: 'status', direction: 'desc' }).map((a) => a.device_id)
    ).toEqual(['a', 'b']);
    expect(
      sortAgents(agents, { key: 'lifecycle', direction: 'asc' }).map((a) => a.device_id)
    ).toEqual(['b', 'a']);
    expect(
      sortAgents(agents, { key: 'health', direction: 'desc' }).map((a) => a.device_id)
    ).toEqual(['a', 'b']);
    expect(sortAgents(agents, { key: 'name', direction: 'asc' }).map((a) => a.device_id)).toEqual([
      'a',
      'b',
    ]);
    expect(sortAgents(agents, { key: 'site', direction: 'desc' }).map((a) => a.device_id)).toEqual([
      'b',
      'a',
    ]);
    expect(
      sortAgents(agents, { key: 'device_id', direction: 'asc' }).map((a) => a.device_id)
    ).toEqual(['a', 'b']);
  });

  it('returns a copy in original order for an unknown sort key', () => {
    const result = sortAgents(agents, { key: 'unknown', direction: 'asc' });
    expect(result).toEqual(agents);
    expect(result).not.toBe(agents);
  });
});
