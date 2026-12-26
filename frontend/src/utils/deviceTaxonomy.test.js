import { describe, expect, it } from 'vitest';

import { buildDevicePayload, roleToLegacyType } from './devicePayload';
import { rolesForFamily } from './deviceRoleFilters';

describe('device taxonomy phone role', () => {
  it('includes Phone in the fallback role catalog', () => {
    const phone = rolesForFamily(null, 'android').find((role) => role.key === 'phone');
    expect(phone).toMatchObject({ key: 'phone', label: 'Phone', kind: 'form_factor' });
  });

  it('maps the phone role to the phone legacy device type', () => {
    expect(roleToLegacyType('phone', null)).toBe('phone');
    expect(buildDevicePayload({ device_role: 'phone' }, null)).toMatchObject({
      device_type: 'phone',
      device_role: 'phone',
    });
  });
});
