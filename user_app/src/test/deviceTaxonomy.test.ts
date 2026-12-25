import { describe, expect, it } from 'vitest'

import { roleToLegacyType, rolesForFamily } from '../utils/deviceTaxonomy'

describe('device taxonomy phone role', () => {
  it('offers Phone in the fallback role catalog', () => {
    const phone = rolesForFamily(null, 'android').find((role) => role.key === 'phone')
    expect(phone).toMatchObject({ key: 'phone', label: 'Phone', kind: 'form_factor' })
  })

  it('maps the phone role to the phone legacy device type', () => {
    expect(roleToLegacyType('phone', null)).toBe('phone')
  })
})
